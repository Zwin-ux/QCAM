extends Node
## The Python worker owns all native CAD data. Only the per-run result comes back.
signal completed(data:Dictionary, title:String)
signal compared(data:Dictionary)
signal planned(data:Dictionary)
signal previewed(data:Dictionary, title:String)
signal reviewed(data:Dictionary)
signal failed(message:String)

const REFERENCES:=["json","tools","f3d","f3z","stl","dxf","nc","gcode","pdf","qimpact"]
var reviewing:=false
var reference_path:=""
var previewing:=false
const LIMIT := 16*1024*1024
const TIMEOUT_MS := 90000
var pid := -1
var started := 0
var output := ""
var title := ""
var worker_file:FileAccess
var comparing:=false
var planning:=false
var creating:=false
var source:=""

func interpreter() -> String:
	var windows:=OS.get_name()=="Windows"
	var home:=OS.get_environment("USERPROFILE" if windows else "HOME")
	if not home.is_absolute_path():
		return ""
	return reader_path(home.path_join(".qcam/ocp-7.7.2"),windows)

# A venv can be left behind after an interrupted package download.
func reader_path(folder:String,windows:bool) -> String:
	var python:=folder.path_join("Scripts/python.exe" if windows else "bin/python")
	if not FileAccess.file_exists(python):
		return ""
	var lib:=folder.path_join("Lib" if windows else "lib")
	var packages:=PackedStringArray([lib]) if windows else PackedStringArray()
	if not windows:
		for version in ["3.9","3.10","3.11","3.12"]:
			packages.append(lib.path_join("python"+version))
	for path in packages:
		if FileAccess.file_exists(path.path_join("site-packages/cadquery_ocp-7.7.2.dist-info/RECORD")):
			return python
	return ""

func setup_command() -> String:
	return ("py -3.11" if OS.get_name()=="Windows" else "python3")+" scripts/setup_geometry.py"

func bundle(path:String,request:Dictionary) -> bool:
	# The archive contains only our own modules. No search path into the
	# user's job directory, including when launched from an exported app.
	var archive:=ZIPPacker.new()
	if archive.open(path)!=OK:
		return false
	var modules:=["reference.py","impact.py"] if previewing else ["step_engine.py","sweep.py","proposal.py","slot_plan.py"]
	for filename in modules:
		var source:=FileAccess.get_file_as_bytes("res://geometry/"+filename)
		var target:String="__main__.py" if filename in ["sweep.py","reference.py"] else filename
		if source.is_empty() or archive.start_file(target)!=OK or archive.write_file(source)!=OK or archive.close_file()!=OK:
			archive.close()
			return false
	if comparing or planning or reviewing or creating:
		var payload:=JSON.stringify(request,"",true,true).to_utf8_buffer()
		if archive.start_file("request.json")!=OK or archive.write_file(payload)!=OK or archive.close_file()!=OK:
			archive.close()
			return false
	return archive.close()==OK

func start(path:String,request:Dictionary={}):
	if pid>0:
		return
	creating=request.has("plate")
	planning=request.has("slot")
	reviewing=request.has("digest")
	comparing=not request.is_empty() and not planning and not reviewing and not creating
	var example:=(comparing or planning) and path==":sample:"
	var ext:=path.get_extension().to_lower()
	title=path.get_file()
	previewing=(request.is_empty() or reviewing) and ext in REFERENCES
	if previewing:
		reference_path=path
	if not example and (not path.is_absolute_path() or (not previewing and ext not in ["step","stp","qsweep"])):
		failed.emit("Choose a supported part, library, program or reference file.")
		return
	if creating and (ext not in ["step","stp"] or FileAccess.file_exists(path)):
		failed.emit("Choose a new .step or .stp filename. Existing files are preserved.")
		return
	if not example and not creating and (not FileAccess.file_exists(path) or FileAccess.get_size(path)>LIMIT):
		failed.emit("Choose a readable file up to 16 MiB.")
		return
	var python:=interpreter()
	if python.is_empty() or not FileAccess.file_exists(python):
		failed.emit("Reader missing or incomplete. In the extracted folder run "+setup_command()+" and try again.")
		return
	worker_file=FileAccess.create_temp(FileAccess.WRITE,"qcam-reader-","pyz")
	if worker_file==null:
		clean()
		failed.emit("Could not prepare the temporary STEP reader.")
		return
	var worker_path:=worker_file.get_path_absolute()
	worker_file.close()
	if not bundle(worker_path,request):
		clean()
		failed.emit("Could not bundle the local geometry reader. Rebuild QCAM.")
		return
	if not previewing:
		source=path
	output=OS.get_user_data_dir().path_join("step-"+Crypto.new().generate_random_bytes(16).hex_encode()+".qpart")
	started=Time.get_ticks_msec()
	# No shell or interpolation of paths into the reader source.
	var args:=PackedStringArray(["-I","-B",worker_path,path,output])
	if creating:
		args.append("--new-plate")
	elif comparing:
		args.append("--tools")
	elif planning:
		args.append("--plan")
	elif reviewing:
		args.append("--impact")
	pid=OS.create_process(python,args)
	if pid<=0:
		clean()
		failed.emit("Could not start the local STEP reader. Check the Python installation.")

func clean():
	worker_file=null
	if not output.is_empty() and FileAccess.file_exists(output):
		DirAccess.remove_absolute(output)
	output=""
	pid=-1

func _process(_delta:float):
	if pid<=0:
		return
	if OS.is_process_running(pid):
		if Time.get_ticks_msec()-started>TIMEOUT_MS:
			cancel()
			failed.emit("The reader exceeded 90 seconds. Try a smaller file.")
		return
	var result
	if FileAccess.file_exists(output) and FileAccess.get_size(output)<=LIMIT*2:
		result=JSON.parse_string(FileAccess.get_file_as_string(output))
	clean()
	var schema:="qcam.choices/1" if comparing else "qcam.part/1"
	if planning:
		schema="qcam.plan/1"
	elif reviewing:
		schema="qcam.impact/1"
	elif previewing:
		schema="qcam.reference/1"
	if not result is Dictionary or result.get("schema","")!=schema:
		var message:="Reader stopped. Check the file and local reader installation."
		failed.emit(str(result.get("error",message)) if result is Dictionary else message)
	elif reviewing:
		reviewed.emit(result)
	elif previewing:
		previewed.emit(result,title)
	elif comparing:
		compared.emit(result)
	elif planning:
		planned.emit(result)
	else:
		completed.emit(result,title)

func cancel():
	if pid>0 and OS.is_process_running(pid):
		OS.kill(pid)
	clean()

func _exit_tree():
	cancel()
