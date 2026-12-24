extends RefCounted

# Historical evidence is display-only. Never restore it into the live workshop.
const Shop = preload("res://workshop.gd")
const Tools = preload("res://tools.gd")
const Shell = preload("res://enclosure.gd")
const HOME := "user://reviews"
const VERSION := "qcam.review/1"
const OBS := "qcam.observation/1"
const DECISIONS := ["Request a measurement","Rule out this tool","No suitable tool","Shortlist for CAM review"]
const OUTCOMES := ["Outcome unknown","Kept","Reworked","Scrapped"]
const STATES := {"candidate":"Candidate","nominal":"Nominal fit","missing":"Check inputs",
	"changed":"Setup changed","hold":"Hold","exclude":"Excluded"}

static func snapshot(app) -> Dictionary:
	var shell:bool=app.case_mode
	var target=Shell.DIAMETER if shell else app.job.depth
	var feature:="P%d  ·  Pocket diameter"%(app.cell.enclosure.focus_index+1) if shell else "Pocket depth"
	var rows:=[]
	for i in range(app.tools.size()):
		var tool:Dictionary=app.tools[i]
		var finding:Dictionary=app.evaluated.results[i]
		rows.append({"name":tool.name,"state":finding.state,"reason":app.evidence(tool,finding),
			"d":tool.d,"flute":tool.flute,"length":tool.overall,"plan":tool.plan,
			"stick":null if shell or not tool.stick else tool.stick,
			"holder":null if shell or not tool.holder else tool.holder,
			"gap_plan":finding.get("planned"),"gap_actual":finding.get("measured")})
	var part:="OpenPocket" if shell else "Camera fixture  ·  Rev B"
	var context:="Nominal dimensions only. No holder or fixture check." if shell else "One endpoint at the jaw. No motion check."
	if not shell:
		context+="\nJaw rise  %s planned    %s actual     ·     Required gap  %s"%[
			mm(app.job.plan_jaw),mm(app.job.jaw),mm(app.job.margin)]
	if not app.machine.is_empty():
		context+="\n%s   ·   %s   ·   Travel  %s × %s × %s mm"%[app.machine.interface,
			app.machine.vise,app.machine.x,app.machine.y,app.machine.z]
	return {"schema":VERSION,"version":ProjectSettings.get_setting("application/config/version"),
		"practice":true,"part":part,"feature":feature,"target":target,"context":context,
		"gap_min":null if shell else app.job.margin,
		"shop":app.shop_title.text,"omitted":app.omitted,"skips":app.omissions,"rows":rows,
		"best":app.evaluated.best,"selected":app.selected,"decision":-1,"note":""}

static func mm(n) -> String:
	return "—" if n==null else "%s mm"%n

static func may_shortlist(row:Dictionary) -> bool:
	return row.state in ["candidate","nominal"]

static func text_ok(v,maximum:int,empty:=false) -> bool:
	return v is String and v.length()<=maximum and (empty or not v.strip_edges().is_empty()) and v==v.strip_escapes()

static func index_ok(v,count:int,low:=0) -> bool:
	return Tools.number(v) and v==floor(v) and v>=low and v<count

static func valid_review(doc) -> bool:
	if not doc is Dictionary or doc.get("schema")!=VERSION or not doc.get("practice") is bool or not doc.practice:
		return false
	for key in ["part","feature","shop","version","note","saved"]:
		if not text_ok(doc.get(key),180):
			return false
	for key in ["context","skips"]:
		var info=doc.get(key)
		if not info is String or not text_ok(info.replace("\n"," "),1200,true):
			return false
	var minimum=doc.get("gap_min")
	if minimum!=null and (not Tools.number(minimum) or minimum<=0 or minimum>7):
		return false
	var target=doc.get("target")
	if not doc.has("target") or (target!=null and (not Tools.number(target) or target<=0 or target>=26)):
		return false
	if doc.part=="OpenPocket" and (target!=Shell.DIAMETER or doc.get("best")!=-1):
		return false
	var rows=doc.get("rows")
	if not rows is Array or rows.is_empty() or rows.size()>5000 or not index_ok(doc.get("omitted"),5001-rows.size()):
		return false
	if not index_ok(doc.get("best"),rows.size(),-1) or not index_ok(doc.get("selected"),rows.size()) or not index_ok(doc.get("decision"),DECISIONS.size()):
		return false
	for row in rows:
		if not row is Dictionary or not text_ok(row.get("name"),96) or not text_ok(row.get("reason"),300):
			return false
		if not row.get("state") is String or not STATES.has(row.state):
			return false
		if (row.get("gap_plan")==null)!=(row.get("gap_actual")==null):
			return false
		for key in ["d","flute","length","plan","stick","holder","gap_plan","gap_actual"]:
			if not row.has(key):
				return false
			if row[key]==null and key in ["stick","holder","gap_plan","gap_actual"]:
				continue
			if not Tools.number(row[key]) or absf(row[key])>5000:
				return false
		if row.d<=0 or row.flute<=0 or row.plan<row.flute or row.plan>=row.length:
			return false
	if doc.best>=0 and rows[int(doc.best)].state!="candidate":
		return false
	return doc.decision!=3 or may_shortlist(rows[int(doc.selected)])

# Only decimal millimetres with at most three decimal places are supported.
# Compare integer micrometres so a value at the limit is treated consistently.
static func microns(raw:String) -> int:
	var s:=raw.strip_edges()
	if s.is_empty() or s.length()>9 or s.count(".")>1 or s.ends_with("."):
		return -1
	for c in s:
		if c not in "0123456789.":
			return -1
	if s.contains(".") and s.get_slice(".",1).length()>3:
		return -1
	var um:=roundi(s.to_float()*1000)
	return um if um>0 and um<=100000 else -1

static func nominal(doc:Dictionary) -> int:
	if doc.target==null:
		return -1
	var scaled:float=doc.target*1000
	return roundi(scaled) if absf(scaled-roundf(scaled))<0.0000001 else -1

static func compare(doc:Dictionary,actual:int,tolerance:int) -> Dictionary:
	var target:=nominal(doc)
	if target<=0 or actual<=0 or actual>100000 or tolerance<=0 or tolerance>=target:
		return {}
	var delta:=actual-target
	return {"target":target,"delta":delta,"excess":maxi(0,absi(delta)-tolerance)}

static func valid_result(doc:Dictionary,item,link:String) -> bool:
	if not item is Dictionary or item.get("schema")!=OBS or item.get("review")!=link:
		return false
	if not text_ok(item.get("saved"),40) or not index_ok(item.get("used"),doc.rows.size(),-1):
		return false
	if not index_ok(item.get("disposition"),OUTCOMES.size()) or not index_ok(item.get("minutes"),10081,-1):
		return false
	if item.disposition==2 and item.minutes<0:
		return false
	if not index_ok(item.get("actual"),100001,1) or not index_ok(item.get("tolerance"),100001,1):
		return false
	return not compare(doc,int(item.actual),int(item.tolerance)).is_empty()

static func save_new(data:Dictionary,base:String,ext:String,validate:Callable) -> String:
	var folder:=ProjectSettings.globalize_path(base)
	var stamp:=Time.get_datetime_string_from_system(true).replace("T"," ")
	data.saved=stamp
	if not validate.call(data) or DirAccess.make_dir_recursive_absolute(folder)!=OK:
		return ""
	var id:="%s_%06d_%08x"%[stamp.replace(":","").replace(" ","_"),int(fmod(Time.get_unix_time_from_system(),1.0)*1000000),randi()]
	var path:=folder.path_join(id+ext)
	var temp:=path+".tmp"
	if FileAccess.file_exists(path) or FileAccess.file_exists(temp):
		return ""
	var f:=FileAccess.open(temp,FileAccess.WRITE)
	if not f:
		return ""
	f.store_string(JSON.stringify(data,"",true,true))
	f.flush()
	var ok:=f.get_error()==OK
	f.close()
	if ok and validate.call(Shop.read_json(temp)) and DirAccess.rename_absolute(temp,path)==OK:
		return path
	DirAccess.remove_absolute(temp)
	return ""

static func save(doc:Dictionary,base:=HOME) -> String:
	return save_new(doc.duplicate(true),base,".qreview",valid_review)

static func load_review(path:String) -> Dictionary:
	var doc=Shop.read_json(path)
	return doc if valid_review(doc) else {}

static func history(base:=HOME) -> Array:
	var out:=[]
	var folder:=ProjectSettings.globalize_path(base)
	if not DirAccess.dir_exists_absolute(folder):
		return out
	for name in DirAccess.get_files_at(folder):
		if name.ends_with(".qreview"):
			out.append(folder.path_join(name))
	out.reverse()
	return out

# Bind results to the exact saved snapshot. They cannot be transferred to an
# edited file, a different copy of the job or the active session by accident.
static func link_id(path:String) -> String:
	return path.get_file()+"/"+FileAccess.get_sha256(path)

static func append_result(path:String,link:String,actual:int,tolerance:int,used:int,disposition:int,minutes:int) -> String:
	var doc:=load_review(path)
	if doc.is_empty() or link_id(path)!=link:
		return ""
	var result:={"schema":OBS,"review":link,"actual":actual,"tolerance":tolerance,
		"used":used,"disposition":disposition,"minutes":minutes}
	return save_new(result,path+".results",".qobs",func(item): return valid_result(doc,item,link))

static func observations(path:String,doc:Dictionary,link:String) -> Array:
	var out:=[]
	var folder:=path+".results"
	if not DirAccess.dir_exists_absolute(folder) or link_id(path)!=link:
		return out
	for name in DirAccess.get_files_at(folder):
		if name.ends_with(".qobs"):
			var raw=Shop.read_json(folder.path_join(name))
			if valid_result(doc,raw,link):
				out.append(raw)
	out.reverse()
	return out

static func label_for(doc:Dictionary,index:int,unknown:String) -> String:
	return unknown if index<0 else doc.rows[index].name

static func result_line(doc:Dictionary,item:Dictionary) -> String:
	var c:=compare(doc,int(item.actual),int(item.tolerance))
	var used:=label_for(doc,int(item.used),"Unknown tool")
	var outcome:String=OUTCOMES[int(item.disposition)]
	if item.minutes>=0:
		outcome+="  ·  %d min rework"%item.minutes
	var band:="Within band" if c.excess==0 else "%.3f mm outside band"%(c.excess/1000.0)
	return "%s    ·    %s\n%s\n%.3f mm measured    ±%.3f mm\nDeviation  %+.3f mm    ·    %s"%[
		used,"Reviewed tool" if item.used==doc.selected else ("Other tool" if item.used>=0 else "Use unconfirmed"),outcome,
		item.actual/1000.0,item.tolerance/1000.0,c.delta/1000.0,band]
