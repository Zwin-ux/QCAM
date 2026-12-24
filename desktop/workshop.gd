extends RefCounted

const Tools = preload("res://tools.gd")
const SCHEMA := "qcam.shop/1"
const HOME := "user://workshops"
const LIMITS := {"x":[0.01,10000],"y":[0.01,10000],"z":[0.01,10000],
	"plan_jaw":[-20,30],"margin":[0.001,7]}
const NAMES := ["mill","interface","vise"]
const MAX_BYTES := 16777216

static func valid_machine(machine) -> bool:
	if not machine is Dictionary or machine.size()!=NAMES.size()+LIMITS.size():
		return false
	for key in NAMES:
		var value=machine.get(key)
		if not value is String or value.length()>36 or value.strip_edges().is_empty() or value!=value.strip_escapes():
			return false
	for key in LIMITS:
		var value=machine.get(key)
		if not Tools.number(value) or value<LIMITS[key][0] or value>LIMITS[key][1]:
			return false
	return true

static func read_json(path:String):
	var stream:=FileAccess.open(path,FileAccess.READ)
	if not stream or stream.get_length()>MAX_BYTES:
		return null
	return JSON.parse_string(stream.get_as_text().trim_prefix("\ufeff"))

# Keep row identities, units and supported geometry. No paths, vendor metadata,
# cutting parameters or measured values survive this projection.
static func inventory(doc) -> Array:
	if not doc is Dictionary or not doc.get("data") is Array or doc.data.size()>5000:
		return []
	var rows:=[]
	var supported:=false
	for item in doc.data:
		var row:={}
		if item is Dictionary:
			var post=item.get("post-process")
			if post is Dictionary and Tools.number(post.get("number")):
				row["post-process"]={"number":post.number}
			if Tools.exclude_reason(item).is_empty():
				supported=true
				var dims:={}
				for key in Tools.DIMS+["TA","RE"]:
					if item.geometry.has(key):
						dims[key]=item.geometry[key]
				row.merge({"type":"flat end mill","unit":item.unit,"geometry":dims})
				if item.has("holder"):
					var h:=Tools.cylinder(item.holder)
					row["holder"]={} if h.is_empty() else {"unit":"millimeters","segments":[
						{"height":h.length,"lower-diameter":h.diameter,"upper-diameter":h.diameter}]}
		rows.append(row)
	return rows if supported else []

static func save(machine:Dictionary,rows:Array,base:=HOME) -> String:
	if not valid_machine(machine):
		return ""
	var data:=inventory({"data":rows})
	if data.is_empty():
		return ""
	var directory:=ProjectSettings.globalize_path(base)
	if DirAccess.make_dir_recursive_absolute(directory)!=OK:
		return ""
	var stamp:=Time.get_datetime_string_from_system(true).replace(":","").replace("T","_")
	var path:=directory.path_join("%s_%08x.qcam"%[stamp,randi()])
	if FileAccess.file_exists(path) or FileAccess.file_exists(path+".tmp"):
		return ""
	var stream:=FileAccess.open(path+".tmp",FileAccess.WRITE)
	if not stream:
		return ""
	stream.store_string(JSON.stringify({"schema":SCHEMA,"machine":machine,"data":data},"",true,true))
	stream.flush()
	var success:=stream.get_error()==OK
	stream.close()
	if success and not restore(path+".tmp").is_empty() and DirAccess.rename_absolute(path+".tmp",path)==OK:
		return path
	DirAccess.remove_absolute(path+".tmp")
	return ""

static func restore(path:String) -> Dictionary:
	var raw=read_json(path)
	if not raw is Dictionary or raw.get("schema")!=SCHEMA or not valid_machine(raw.get("machine")):
		return {}
	var parsed:=Tools.parse_library(raw)
	if parsed.is_empty():
		return {}
	return {"machine":raw.machine,"tools":parsed,"count":raw.data.size()}

static func saved(base:=HOME) -> Array:
	var out:=[]
	if not DirAccess.dir_exists_absolute(ProjectSettings.globalize_path(base)):
		return out
	var entries:=DirAccess.get_files_at(base)
	entries.reverse()
	for filename in entries:
		if filename.ends_with(".qcam"):
			var path:String=base.path_join(filename)
			var raw=read_json(path)
			if raw is Dictionary and raw.get("schema")==SCHEMA and valid_machine(raw.get("machine")):
				out.append({"title":raw.machine.mill+"   ·   "+filename.left(17).replace("_"," ")+" UTC","path":path})
	return out
