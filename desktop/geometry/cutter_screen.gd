extends RefCounted
## Conservative full-wall sizing for straight flat end mills, in mm.
## No workshop coordinate transform, stock, holder sweep or toolpath is implied.
const Tools = preload("res://tools.gd")
const EPS := 0.00001
const MATCH := 0
const REVIEW := 1
const EXCLUDE := 2
const STATES := ["Size match","Review","Excluded"]

static func fmt(n:float) -> String:
	return String.num(n,5).trim_suffix(".0")

static func positive(n) -> bool:
	return Tools.number(n) and n>0

static func vertical(axis,sign:int=1) -> bool:
	return axis is Array and axis.size()==3 and Tools.number(axis[0]) and Tools.number(axis[1]) and Tools.number(axis[2]) and absf(axis[0])<EPS and absf(axis[1])<EPS and absf(axis[2]-sign)<EPS

static func requirements(part:Dictionary,f:Dictionary) -> Dictionary:
	var spec:={"limit":0.0,"depth":0.0,"reach":0.0,"basis":"","hold":"","blocked":false}
	if f.get("kind")=="Bore segment":
		spec.hold="Only a wall segment is known. Verify both ends and the full depth."
		return spec
	if not vertical(f.get("axis")):
		spec.hold="This screen requires a +Z opening. Review the setup orientation."
		return spec
	var center=f.get("center")
	var bounds=part.get("bounds")
	if (not positive(f.get("depth")) or not center is Array or center.size()!=3
		or not Tools.number(center[2]) or not bounds is Array or bounds.size()!=6
		or not Tools.number(bounds[5]) or not Tools.number(bounds[2])
		or bounds[5]+EPS<center[2] or bounds[2]-EPS>center[2]-f.depth):
		spec.hold="The floor and part bounds need verification."
		return spec
	spec.depth=f.depth
	# Keep the planned holder above the entire part even for a recessed opening.
	spec.reach=f.depth+maxf(0.0,bounds[5]-center[2])
	match f.kind:
		"Blind hole","Through hole":
			if positive(f.get("diameter")):
				spec.limit=f.diameter
				spec.basis="Hole diameter"
		"Slot":
			if f.get("profile")=="obround" and positive(f.get("width")):
				spec.limit=f.width
				spec.basis="Slot width"
		"Pocket":
			if f.get("profile")=="rounded_rectangle" and positive(f.get("width")) and positive(f.get("corner_radius")):
				spec.limit=minf(f.width,2.0*f.corner_radius)
				spec.basis="Corner R"+fmt(f.corner_radius)
			if f.has("islands"):
				# This screen checks a single cutter covering the complete floor.
				# Boundary separation alone cannot prove access to all of it.
				spec.hold="Raised material inside the pocket. Verify the full cutter path in CAM."
				var gap=f.get("gap")
				if not gap is Dictionary or not positive(gap.get("distance")):
					spec.hold="Floor gap unavailable. Review the island boundaries in CAM."
				elif spec.limit<=0 or gap.distance<spec.limit:
					spec.limit=gap.distance
					spec.basis="Floor gap "+fmt(spec.limit)+" mm"
	if not positive(spec.limit):
		if spec.hold.is_empty():
			spec.hold="Profile not verified. A bounding box cannot establish cutter fit."
		return spec
	var probes=f.get("access")
	if not probes is Array or probes.size()!=(2 if f.kind=="Through hole" else 1):
		spec.hold="Opening access is unknown."
		return spec
	for i in probes.size():
		var p=probes[i]
		if not p is Dictionary or not vertical(p.get("direction"),1 if i==0 else -1):
			spec.hold="Probe direction is unverified."
			return spec
		if p.get("status")=="obstruction":
			spec.blocked=true
			spec.hold=("Opening" if i==0 else "Opposite end")+" obstructed. Review access in CAM."
			return spec
		if p.get("status")!="at_bounds" and (p.get("status")!="no_sample_hit" or not positive(p.get("rays"))):
			spec.hold="Obstruction checks are incomplete."
			return spec
	if f.kind!="Pocket" and spec.depth>3*spec.limit:
		spec.hold="Depth exceeds 3× the opening. Verify tool reach."
	return spec

static func measurement_issue(t:Dictionary,s:Dictionary) -> String:
	var input:String=t.get("measured_text","").strip_edges()
	if input.is_empty():
		return ""
	if not input.is_valid_float() or not positive(input.to_float()):
		return "Enter measured projection in mm, or clear the field."
	var length:=input.to_float()
	if length<t.flute or length>=t.overall:
		return "Measured projection must cover the flute and leave tool length to hold."
	if length<=s.reach+EPS:
		return "Measured projection does not clear the part top. Review holder geometry."
	if absf(length-t.plan)>EPS:
		return "Measured projection differs from the library. Reconcile the setup."
	return ""

static func evaluate(t:Dictionary,s:Dictionary) -> Dictionary:
	var result:={"state":REVIEW,"issue":""}
	for field in ["d","flute","plan","overall"]:
		if not positive(t.get(field)):
			result.issue="Missing or invalid cutter dimensions."
			return result
	if t.plan>=t.overall or t.flute>t.plan:
		result.issue="Check exposed length against flute and overall length."
		return result
	if s.limit<=0:
		result.issue=s.hold
		return result
	var failures:=PackedStringArray()
	var holds:=PackedStringArray()
	if t.d>s.limit+EPS:
		failures.append("Diameter exceeds the limit by %s mm."%fmt(t.d-s.limit))
	elif t.d>=s.limit-EPS:
		holds.append("At the diameter limit. Review the cutting strategy.")
	if t.flute<s.depth-1e-9:
		failures.append("Cutting edge is %s mm short of full wall depth."%fmt(s.depth-t.flute))
	var measured:=measurement_issue(t,s)
	if not measured.is_empty():
		holds.append(measured)
	elif t.plan<=s.reach+EPS:
		holds.append("Planned holder does not clear the part top. Verify projection.")
	if t.get("repeated",false):
		holds.append("Duplicate tool number. Resolve the source rows.")
	if t.get("unverified",false) and not t.get("confirmed",false):
		holds.append("Verify a square tip and zero taper.")
	if not failures.is_empty():
		result.state=EXCLUDE
		result.issue=" ".join(failures)
	elif not s.hold.is_empty():
		result.issue=s.hold
	elif not holds.is_empty():
		result.issue=holds[0]
	else:
		result.state=MATCH
		result.issue="Listed dimensions pass. Check measured reach, holder, fixture and path in CAM."
	return result

static func compare(tools:Array,spec:Dictionary) -> Dictionary:
	# Preserve source order within each group. No performance ranking.
	var groups:=[[],[],[]]
	for i in tools.size():
		var r:=evaluate(tools[i],spec)
		r.index=i
		groups[r.state].append(r)
	return {"rows":groups[0]+groups[1]+groups[2],"matches":groups[0].size(),
		"review":groups[1].size(),"excluded":groups[2].size()}
