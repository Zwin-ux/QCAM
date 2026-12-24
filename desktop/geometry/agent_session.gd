extends Node
## Local, one-slot transport. No TCP listener, provider key or project path
## in the protocol. A new private directory is created for every connection.
const Controls=preload("res://geometry/agent_controls.gd")
const BRIDGE="res://geometry/qcam_agent.py"
const OWNER_ONLY=0x1c0 # POSIX 0700
const TTL_MS=15*60*1000
var view
var controls
var folder:=""
var waiting:=""
var deadline:=0
var next_poll:=0
var dialog:=AcceptDialog.new()
var permission:=CheckButton.new()
var consent:Label
var stop_button:Button
var notice:Label
var copy_buttons:=[]
var start_over:Button
var copy_prompt:Button

func build(owner,header:Control,left:float):
	view=owner
	set_process(false)
	var app=view.app
	var status:HBoxContainer=app.row(header,6)
	status.position=Vector2(left,10)
	stop_button=app.action(status,"Stop agent",end_session,true)
	stop_button.tooltip_text="End this connection and cancel pending checks"
	notice=app.text(status,"",14,app.DIM)
	status.hide()
	add_child(dialog)
	dialog.title="Agent access"
	dialog.add_theme_stylebox_override("panel",app.skin(app.PANEL,8,22,18))
	dialog.get_ok_button().text="Close"
	app.paint(dialog.get_ok_button(),false)
	dialog.get_ok_button().add_theme_stylebox_override("normal",app.skin(app.RAISED,8,22,7))
	var body:=VBoxContainer.new()
	dialog.add_child(body)
	body.add_theme_constant_override("separation",14)
	body.custom_minimum_size=Vector2(512,0)
	app.text(body,"Share this slot",21)
	consent=app.text(body,"",16,app.INK,true)
	permission.text="Allow edits to the extra fixture box"
	body.add_child(permission)
	app.paint(permission,false)
	permission.add_theme_stylebox_override("normal",app.skin(app.DEEP,9,12,9))
	permission.add_theme_color_override("font_disabled_color",app.DIM)
	permission.add_theme_color_override("button_checked_color",app.GREEN)
	permission.add_theme_color_override("button_unchecked_color",app.DIM)
	app.text(body,"Paste a launch command in a trusted terminal. Your AI provider may receive these dimensions. The test command checks the connection locally without AI.",15,app.DIM,true)
	var bar:HBoxContainer=app.row(body,5)
	for title in ["Claude Code","Codex","test command"]:
		var client:String=["claude","codex","test"][copy_buttons.size()]
		copy_buttons.append(app.action(bar,"Copy "+title,connect_client.bind(client),client=="claude"))
	var actions:HBoxContainer=app.row(body)
	copy_prompt=app.action(actions,"Copy example prompt",example)
	start_over=app.action(actions,"Restore starting setup",restore)
	app.text(body,"The connection expires after 15 minutes, or when you leave or change the setup yourself. Simulation only.",14,app.DIM,true)

	# Wrapped labels must know the line width before the first native popup.
	for item in body.get_children():
		if item is Label:
			item.custom_minimum_size.x=512
			item.size.x=512
	dialog.unresizable=true

func open():
	if view.reader.pid>0:
		return
	if not folder.is_empty() and not controls.in_scope():
		end_session()
	if folder.is_empty():
		if not view.planner.visible and view.planner.available() and not view.motion.visible:
			view.planner.open()
		permission.button_pressed=false
		var candidate=Controls.new()
		var problem:String=candidate.begin(view,false)
		if not problem.is_empty():
			view.status(problem,view.app.GOLD)
			return
		var setup:Dictionary=candidate.inspect()
		consent.text="Share slot dimensions, stock, fixture bounds, holder settings and %d eligible tools. The agent can preview changes, run geometry checks and replay results."%setup.tools.size()
		if not FileAccess.file_exists(view.reader.interpreter()):
			consent.text="Run "+view.reader.setup_command()+" from the extracted QCAM folder first. This installs the local STEP reader."
	for b in copy_buttons:
		b.disabled=not FileAccess.file_exists(view.reader.interpreter())
	permission.disabled=not folder.is_empty()
	copy_prompt.visible=not folder.is_empty()
	start_over.visible=not folder.is_empty()
	dialog.popup_centered(Vector2i(580,445 if not folder.is_empty() else 400))

func example():
	DisplayServer.clipboard_set("Use QCAM to inspect the shared slot, then simulate the current draft. Keep the fixture, holder, diameter and layer settings fixed. If the holder hits, try one eligible tool with longer reach and the same diameter. Replay the result and explain the first contact and what remains unchecked. Use only the QCAM tools.")
	dialog.hide()
	view.status("Copied a starting question for your connected agent.",view.app.DIM)

func connect_client(client:String):
	if folder.is_empty():
		var problem:=begin(permission.button_pressed)
		if not problem.is_empty():
			consent.text=problem
			return
	DisplayServer.clipboard_set(command(client))
	dialog.hide()
	view.status("Command copied. Paste in "+("PowerShell" if OS.get_name()=="Windows" else "Terminal")+". Use More actions to restore the starting setup.",view.app.DIM)

func quoted(path:String) -> String:
	return "'"+path.replace("'","''" if OS.get_name()=="Windows" else "'\\''")+"'"

func command(client:String) -> String:
	var prefix:="& " if OS.get_name()=="Windows" else ""
	return prefix+quoted(view.reader.interpreter())+" -I -B "+quoted(folder.path_join("qcam_agent.py"))+" "+client

func write_file(name:String,data:PackedByteArray) -> bool:
	var file:=FileAccess.open(folder.path_join(name),FileAccess.WRITE)
	if not file:
		return false
	file.store_buffer(data)
	file.flush()
	var ok:=file.get_error()==OK
	file.close()
	return ok

func begin(edit_box:bool) -> String:
	if not folder.is_empty():
		return "End the current connection first."
	controls=Controls.new()
	var issue:String=controls.begin(view,edit_box)
	if not issue.is_empty():
		return issue
	var root:=OS.get_user_data_dir().path_join("agent-"+Crypto.new().generate_random_bytes(16).hex_encode())
	if DirAccess.make_dir_absolute(root)!=OK:
		return "Could not create the local session."
	folder=root
	var bridge:=FileAccess.get_file_as_bytes(BRIDGE)
	if (OS.get_name()!="Windows" and FileAccess.set_unix_permissions(root,OWNER_ONLY)!=OK) or bridge.is_empty() or not write_file("qcam_agent.py",bridge) or not write_file("active",PackedByteArray()):
		end_session()
		return "Could not prepare the local bridge."
	deadline=Time.get_ticks_msec()+TTL_MS
	stop_button.get_parent().show()
	notice.text="Waiting"
	set_process(true)
	return ""

func restore():
	if controls and not folder.is_empty() and waiting.is_empty():
		var restored:Dictionary=controls.execute("qcam_reset",{"revision":controls.revision})
		if restored.has("error"):
			consent.text=restored.error
			return
		notice.text="Restored"
		dialog.hide()

func end_session():
	if folder.is_empty():
		return
	set_process(false)
	dialog.hide()
	stop_button.get_parent().hide()
	if not waiting.is_empty() and view.reader.pid>0:
		view.stop()
	if view.motion.visible:
		view.motion.pause()
	for name in ["active","request","reply","sending","responding","client","qcam_agent.py"]:
		var path:=folder.path_join(name)
		if FileAccess.file_exists(path):
			DirAccess.remove_absolute(path)
	DirAccess.remove_absolute(folder)
	folder=""
	waiting=""
	controls=null

func answer(id:String,data:Dictionary):
	var encoded:=JSON.stringify({"id":id,"result":data},"",true,true).to_utf8_buffer()
	if not write_file("responding",encoded) or DirAccess.rename_absolute(folder.path_join("responding"),folder.path_join("reply"))!=OK:
		end_session()
	elif data.has("error"):
		notice.text="Held"

func _process(_delta:float):
	var now:=Time.get_ticks_msec()
	if now>=deadline or not view.is_visible_in_tree():
		end_session()
		return
	if now<next_poll:
		return
	next_poll=now+90
	if not waiting.is_empty():
		if view.reader.pid<=0:
			var result:Dictionary=controls.finish()
			var id:=waiting
			waiting=""
			if not controls.in_scope():
				end_session()
				return
			notice.text="Checked" if not result.has("error") else "Held"
			answer(id,result)
		return
	if not controls.in_scope() or view.reader.pid>0:
		end_session()
		return
	var path:=folder.path_join("request")
	if not FileAccess.file_exists(path):
		return
	var raw:Variant=null
	if FileAccess.get_size(path)<=4096:
		raw=JSON.parse_string(FileAccess.get_file_as_string(path))
	DirAccess.remove_absolute(path)
	if not raw is Dictionary or not raw.get("id") is String or raw.id.length()!=32 or not raw.get("name") is String or not raw.get("args") is Dictionary:
		end_session()
		return
	if dialog.visible:
		answer(raw.id,{"error":"Session settings open. Wait for the user to close them."})
		return
	var data:Dictionary=controls.execute(raw.name,raw.args)
	notice.text={"qcam_preview":"Preview","qcam_reset":"Restored","qcam_inspect":"Inspected","qcam_replay":"Replay","qcam_simulate":"Checking"}.get(raw.name,"Held")
	if data.has("pending"):
		waiting=raw.id
	else:
		answer(raw.id,data)

func _exit_tree():
	end_session()
