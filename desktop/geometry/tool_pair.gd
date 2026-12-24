extends RefCounted
## Compare the first stopped move to the same point on a completed cut.
## Callers supply reports from a single geometry batch.

static func finished(r:Dictionary) -> bool:
	return not r.moves.is_empty() and r.moves.size()==r.count and r.moves.back().hit==null and r.moves.back().total_removed>0

static func matches(stop:Dictionary,other:Dictionary) -> bool:
	if stop.moves.is_empty() or stop.moves.back().hit==null or not finished(other):
		return false
	if stop.count!=other.count or stop.moves.size()>other.moves.size():
		return false
	for field in ["part","stock","fixtures"]:
		if stop[field]!=other[field]:
			return false
	for field in ["diameter","holder_length","holder_diameter"]:
		if stop.tool[field]!=other.tool[field]:
			return false
	for i in stop.moves.size():
		var a:Dictionary=stop.moves[i]
		var b:Dictionary=other.moves[i]
		if a.start!=b.start or a.end!=b.end or a.mode!=b.mode or b.hit!=null:
			return false
	var hit:Dictionary=stop.moves.back().hit
	if not is_finite(hit.fraction) or hit.fraction<0 or hit.fraction>1:
		return false
	for k in 3:
		var move:Dictionary=stop.moves.back()
		if absf(lerpf(move.start[k],move.end[k],hit.fraction)-hit.tip[k])>0.00001:
			return false
	return true

static func find(reports:Array,selected:int,previous:int) -> Vector2i:
	var none:=Vector2i(-1,-1)
	if selected<0 or selected>=reports.size():
		return none
	var active:Dictionary=reports[selected]
	if finished(active):
		if previous>=0 and previous<reports.size() and matches(reports[previous],active):
			return Vector2i(previous,selected)
		var first:=-1
		for i in reports.size():
			if matches(reports[i],active):
				if reports[i].moves.back().hit.component=="Holder":
					return Vector2i(i,selected)
				if first<0:
					first=i
		return Vector2i(first,selected) if first>=0 else none
	for i in reports.size():
		if matches(active,reports[i]):
			return Vector2i(selected,i)
	return none

# A scaled side profile of the modeled cylinders. Both tools share a scale
# and a tip datum. No inferred clearance or invented fixture cross-section.
static func profile(report:Dictionary,x:int,scale_factor:float,hit:String) -> String:
	var svg:=""
	for key in report.sections:
		var s:Array=report.sections[key]
		var color:String="#bb4227" if hit==key else {"Flutes":"#138174","Shank":"#828b97","Holder":"#313740"}[key]
		var radius:float=s[1]*scale_factor
		svg+='<rect x="%f" y="%f" width="%f" height="%f" fill="%s"/>'%[x-radius,208-(s[0]+s[2])*scale_factor,radius*2,s[2]*scale_factor,color]
	return svg

static func html(view,a:Dictionary,b:Dictionary,ids:Vector2i,source:String,origin:String,skipped:int,first:int) -> String:
	if not matches(a,b):
		return ""
	var hit:Dictionary=a.moves.back().hit
	var witness:String=view.dims(hit.witness,", ")+" mm" if hit.witness!=null else "No surface point reported"
	var scale_factor:=minf(196.0/(maxf(a.tool.projection,b.tool.projection)+a.tool.holder_length),200.0/a.tool.holder_diameter)
	var svg:=profile(a,150,scale_factor,hit.component)+profile(b,450,scale_factor,"")
	var fields:=""
	for item in [["Projection","projection"],["Flute length","flute"],["Cutter Ø","diameter"],["Shank Ø","shank_diameter"],["Holder Ø","holder_diameter"],["Holder length","holder_length"]]:
		fields+="<tr><th>%s</th><td>%s mm</td><td>%s mm</td></tr>"%[item[0],view.mm(a.tool[item[1]]),view.mm(b.tool[item[1]])]
	var job:String=view.title.text.replace("\\","/").get_file().xml_escape()
	var name:String=source.replace("\\","/").get_file().xml_escape()
	var setup:String="Stock bounds "+view.dims(a.stock,", ")+" mm"
	for fixture in a.fixtures:
		setup+="<br>"+fixture.name.xml_escape()+" bounds "+view.dims(fixture.bounds,", ")+" mm"
	return """<!doctype html><html lang="en"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>QCAM · Tool comparison</title>
<style>
body{font:16px/1.45 system-ui,sans-serif;color:#22272d;margin:32px auto;padding:0 20px;max-width:720px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
header,footer,small{color:#545c65;font-size:14px}header{border-bottom:1px solid #ddd;padding-bottom:12px}
h1{font-size:28px;letter-spacing:-.7px;margin:22px 0 4px}p{margin:6px 0 14px}
table{border-collapse:collapse;width:100%;margin:16px 0}td,th{text-align:left;padding:5px 0;border-bottom:1px solid #ddd;width:33%}
svg{display:block;width:100%;max-height:235px;background:#f5f6f7;border-radius:12px}
text{font:600 15px system-ui;text-anchor:middle}b{color:#a6371e}strong{color:#096a60}
@media print{body{font-size:12px;margin:0}header,footer,small{font-size:11px}svg{max-height:160px}}
</style>
<header>QCAM &nbsp; · &nbsp; Local snapshot &nbsp; · &nbsp; {date} UTC</header>
<h1>Two tools at the same tip position</h1>
<p>{job} · {origin}<br>Library &nbsp; {name} · {skipped} skipped · Model ranked T{first} first</p>
<p><b>T{left} · {component} touches {obstacle}.</b> Move {move} of {count} stopped at {percent}%. {endpoint} Motion beyond contact is unchecked.</p>
<p><strong>T{right} · No conflict detected.</strong> All {count} moves checked with modeled geometry. Clearance margins unverified.</p>
<svg viewBox="0 0 600 252" role="img" aria-label="Tool profiles at a common tip height">
<path d="M20 208H580" stroke="#9da6ac" stroke-dasharray="4 4"/>{diagram}
<text x="150" y="235">T{left} · {p} mm</text><text x="450" y="235">T{right} · {q} mm</text></svg>
<small>Modeled tool profiles to a common scale. Red marks the contacting component.</small>
<table><tr><th>Assembly</th><th>T{left}</th><th>T{right}</th></tr>{fields}</table>
<p>Tip XYZ &nbsp; {tip} mm<br>Contact XYZ &nbsp; {witness}<br>{setup}</p>
<footer>The model ranks tools using synthetic training data. Geometry checks use library projection and the job holder. Verify the assembly, setup and path in CAM. This historical comparison gives no machining approval.</footer></html>""".format({
		"date":Time.get_datetime_string_from_system(true,true),"origin":origin.xml_escape(),"skipped":skipped,"first":first,
		"left":ids.x,"right":ids.y,"component":hit.component.xml_escape(),"move":a.moves.size(),"count":int(a.count),
		"endpoint":"Both endpoints miss this contact." if hit.fraction>0 and not hit.pair_at_end else "",
		"percent":"%.1f"%(hit.fraction*100),"diagram":svg,"p":view.mm(a.tool.projection),"q":view.mm(b.tool.projection),
		"fields":fields,"tip":view.dims(hit.tip,", "),"witness":witness,"setup":setup,
		"job":job,"name":name,"obstacle":hit.obstacle.xml_escape()})
