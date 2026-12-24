extends RefCounted

# All lengths are millimetres. Missing measurements never inherit example values.
const DIMS := ["DC", "LCF", "LB", "SFDM", "OAL"]
const EXAMPLE := [
	{"name":"T4    Ø10", "part":"Haas 03-0535", "d":10.0, "flute":22.0, "plan":32.0, "overall":72.0, "stick":24.0, "holder":34.0},
	{"name":"T7    Ø10", "part":"Haas 03-0535", "d":10.0, "flute":22.0, "plan":32.0, "overall":72.0, "stick":32.0, "holder":34.0},
	{"name":"T9    Ø8", "part":"Haas 03-0534", "d":8.0, "flute":16.0, "plan":32.0, "overall":63.0, "stick":32.0, "holder":34.0},
]

static func number(n) -> bool:
	return (n is int or n is float) and is_finite(n)

# The motion worker models a single cylinder. Retain enough evidence to
# prevent a supplied holder being silently replaced by the job default.
static func cylinder(holder) -> Dictionary:
	if not holder is Dictionary or holder.get("unit") not in ["inches","millimeters"]:
		return {}
	var segments=holder.get("segments")
	if not segments is Array or segments.size()!=1 or not segments[0] is Dictionary:
		return {}
	var s:Dictionary=segments[0]
	var k:=25.4 if holder.unit=="inches" else 1.0
	for key in ["height","lower-diameter","upper-diameter"]:
		if not number(s.get(key)) or s[key]*k<0.01 or s[key]*k>2000:
			return {}
	if s["lower-diameter"]!=s["upper-diameter"]:
		return {}
	return {"diameter":s["lower-diameter"]*k,"length":s.height*k}

static func exclude_reason(item) -> String:
	if not item is Dictionary or item.get("type")!="flat end mill":
		return "unsupported tool type"
	if item.get("unit") not in ["inches","millimeters"]:
		return "unknown units"
	var g=item.get("geometry")
	if not g is Dictionary:
		return "missing dimensions"
	var k:=25.4 if item.unit=="inches" else 1.0
	for field in DIMS:
		if not number(g.get(field)) or g[field]*k<0.001 or g[field]*k>5000:
			return "invalid or missing dimensions"
	# Absent geometry needs operator confirmation. A supplied invalid value is never eligible.
	for field in ["RE","TA"]:
		if g.has(field) and (not number(g[field]) or g[field]!=0):
			return "unsupported radius or taper"
	if g.LB>=g.OAL:
		return "stickout reaches or exceeds total length"
	if g.LCF>g.LB:
		return "cutting edge exceeds exposed length"
	if g.SFDM!=g.DC or (g.has("shoulder-diameter") and (not number(g["shoulder-diameter"]) or g["shoulder-diameter"]!=g.DC)):
		return "unequal cutter, shank or shoulder diameters"
	if item.has("shaft"):
		var shaft=item.shaft
		if not shaft is Dictionary or not shaft.get("segments",[]) is Array or not shaft.get("segments",[]).is_empty():
			return "unsupported shaft geometry"
	return ""

static func skip_summary(skips:Dictionary) -> String:
	var lines:=PackedStringArray()
	for reason in skips:
		lines.append("%s × %s"%[skips[reason],reason])
	return "\n".join(lines)

static func parse_library(doc,skips:Dictionary={}) -> Array:
	skips.clear()
	var out := []
	if not doc is Dictionary or not doc.get("data") is Array or doc.data.size() > 5000:
		return out
	var counts := {}
	for row in doc.data:
		if row is Dictionary and row.get("post-process") is Dictionary:
			var n=row["post-process"].get("number")
			if number(n) and n>0 and n==floor(n) and n<100000:
				counts[int(n)]=counts.get(int(n),0)+1
	var i := 0
	for item in doc.data:
		i += 1
		var reason:=exclude_reason(item)
		if not reason.is_empty():
			skips[reason]=skips.get(reason,0)+1
			continue
		var g:Dictionary=item.geometry
		var k := 25.4 if item.unit == "inches" else 1.0
		var post = item.get("post-process")
		var no = post.get("number") if post is Dictionary else null
		var ident := "Row %d" % i
		var repeated:=false
		var tool_number:=0
		if number(no) and no > 0 and no == floor(no) and no < 100000:
			tool_number=int(no)
			ident += "  T%d" % no
			repeated=counts[int(no)]>1
		var name = item.get("description")
		if not name is String or name.strip_edges().is_empty():
			name = "Flat end mill"
		out.append({"identity":ident, "tool_number":tool_number, "unverified":not g.has("RE") or not g.has("TA"),"confirmed":false,"repeated":repeated, "name":ident+"    Ø"+str(g.DC*k), "part":name.strip_escapes().left(36), "d":g.DC*k,
			"flute":g.LCF*k, "plan":g.LB*k, "overall":g.OAL*k, "stick":0.0, "holder":0.0})
		if item.has("holder"):
			out.back()["library_holder"]=cylinder(item.holder)
	return out

static func check(t:Dictionary, job:Dictionary, machine:Dictionary={}) -> Dictionary:
	# This prototype is deliberately bounded to the example camera fixture.
	var issue := ""
	var state := "inspect"
	if job.get("depth")==null:
		return {"state":"missing","issue":"Enter a pocket depth from 0.01 to 25.99 mm."}
	if t.get("repeated",false):
		return {"state":"missing","issue":"Duplicate tool number. Resolve the mapping in the source library."}
	if t.get("unverified",false) and not t.get("confirmed",false):
		return {"state":"missing","issue":"Radius or taper is missing. Check this row against the actual cutter."}
	if t.plan>180:
		return {"state":"exclude","issue":"Planned stickout exceeds the 180 mm study limit."}
	if t.d > 12:
		issue = "Cutter exceeds the R6 corner."
	elif t.flute < job.depth:
		issue = "Cutting edge is too short for the full wall."
	elif not machine.is_empty() and (machine.x<42-t.d or machine.y<24-t.d or machine.z<job.depth):
		issue = "The full wall requires more tool travel than this mill provides."
	elif t.holder <= t.d:
		issue = "Enter the widest holder diameter."
		state = "missing"
	elif t.stick < t.flute or t.stick >= t.overall:
		issue = "Check tip-to-holder length against flute and overall length."
		state = "missing"
	elif job.jaw == null or job.plan_jaw == null or job.margin == null:
		issue = "Enter the jaw heights and shop clearance."
		state = "missing"
	elif job.margin <= 0 or job.margin > 7:
		issue = "Allowance must be positive and fit the 7 mm wall."
		state = "missing"
	if not issue.is_empty():
		return {"state":"exclude" if state=="inspect" else state, "issue":issue}
	var side:float = 7.0 + (t.d - t.holder) / 2
	var p:float = t.plan - job.depth
	var m:float = t.stick - job.depth
	var planned := maxf(p - job.plan_jaw, side)
	var measured := maxf(m - job.jaw, side)
	if minf(p,m) < job.margin:
		state = "hold"
		issue = "Holder is too close to the top of the plate."
	elif minf(planned,measured) < job.margin:
		state = "hold"
		issue = "Holder and jaw overlap at full depth." if measured < 0 else "Review jaw clearance against the required gap."
	elif absf(t.plan-t.stick)>1e-9 or absf(job.plan_jaw-job.jaw)>1e-9:
		state = "changed"
		issue = "Geometry changed. Reconcile the model and setup."
	else:
		state = "candidate"
		issue = "Fits this section. Verify the complete job in CAM."
	return {"state":state, "issue":issue, "planned":planned, "measured":measured, "side":side}

# Rank confirmed matches by the smaller of top and jaw separation.
# Ties keep source order. A changed assembly can never win the ranking.
static func shortlist(tools:Array,job:Dictionary,machine:Dictionary={}) -> Dictionary:
	var results:=[]
	var best:=-1
	var best_gap:=-INF
	var candidates:=0
	var missing:=0
	for i in range(tools.size()):
		var t:Dictionary=tools[i]
		var result:=check(t,job,machine)
		results.append(result)
		if result.state=="candidate":
			candidates+=1
			var gap:=minf(result.measured,t.stick-job.depth)
			if gap>best_gap:
				best_gap=gap
				best=i
		if result.state in ["missing","changed"]:
			missing+=1
	return {"results":results,"best":best,"gap":best_gap,"candidates":candidates,"unresolved":missing}
