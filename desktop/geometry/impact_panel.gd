extends ScrollContainer
## Keep observations local to one export. Replacing the file clears this draft.
const Review=preload("res://review.gd")
const LABELS:={"job":"Job code","revision":"Revision","assembly":"Assembly ID","holder":"Holder ID","reviewer":"Reviewer","observed":"Projection, mm","uncertainty":"Uncertainty, ±mm","limit":"Shop limit, ±mm"}
var base:="user://assembly-reviews"
var host
var view
var edits:={}
var row:=OptionButton.new()
var method:=OptionButton.new()
var confirm:Button
var demo:Button
var run:Button
var save:Button
var folder:Button
var digest:=""
var original:=""
var result:={}
var last_path:=""
var watch:=0.0
var practice:=false
var confirmed:=false

func build(parent):
	host=parent
	view=host.view
	var app=view.app
	hide()
	custom_minimum_size.x=376
	horizontal_scroll_mode=SCROLL_MODE_DISABLED
	follow_focus=true
	var panel:PanelContainer=app.frame(self,app.PANEL,18,12)
	panel.size_flags_horizontal=SIZE_EXPAND_FILL
	panel.size_flags_vertical=SIZE_EXPAND_FILL
	var form:VBoxContainer=app.column(panel,6)
	var top:HBoxContainer=app.row(form)
	app.text(top,"Assembly check",18)
	app.gap(top)
	demo=app.action(top,"Fill example",fill_example)
	form.add_child(row)
	app.paint(row,false)
	row.item_selected.connect(change_row)
	for key in LABELS:
		var line:HBoxContainer=app.row(form,4)
		app.text(line,LABELS[key],14,app.DIM).custom_minimum_size.x=140
		var edit:LineEdit=app.editor(line)
		edit.size_flags_horizontal=SIZE_EXPAND_FILL
		edit.max_length=32
		edit.text_changed.connect(func(_s): invalidate())
		edits[key]=edit
	form.add_child(method)
	app.paint(method,false)
	for name in ["Measurement source…","Manual","Presetter","Practice"]:
		method.add_item(name)
	method.item_selected.connect(func(_i): invalidate())
	confirm=app.action(form,"",toggle_confirm)
	app.text(form,"Confirm one assembly and holder for all linked uses. Measure tip to holder nose.",14,app.DIM,true)
	var actions:HBoxContainer=app.row(form)
	run=app.action(actions,"Check change",check_change,true)
	save=app.action(actions,"Save record",save_result)
	folder=app.action(actions,"Folder",show_folder)
	folder.tooltip_text="Reveal local assembly reviews"
	save.disabled=true
	view.reader.reviewed.connect(complete)

func reset():
	host.clear_report()
	hide()
	original=""
	digest=""
	row.clear()
	result={}
	last_path=""
	for edit in edits.values():
		edit.clear()
	method.select(0)
	save.disabled=true
	unconfirm()

func start(data:Dictionary):
	reset()
	if not host.library.has("operations") or host.library.get("qcam")!=2 or host.library.operations.is_empty():
		return
	digest=data.digest
	original=data.body
	practice=host.library.get("practice")==true
	demo.visible=practice
	for i in host.library.data.size():
		var post=host.library.data[i].get("post-process")
		var n=post.get("number") if post is Dictionary else null
		var tag:="" if n==null or not (n is float or n is int) or n<1 or n>=100000 or n!=floor(n) else "    ·    T%d"%n
		row.add_item("Document row %d"%[i+1]+tag)
	show()
	scroll_vertical=0
	view.status("Practice export   ·   Example measurements only." if practice else "One export   ·   Enter local codes and a measured projection. Motion unchecked.",view.app.DIM)

func fill_example():
	if not practice:
		return
	row.select(0)
	for key in LABELS:
		edits[key].text={"job":"Plate42","revision":"C","assembly":"A17","holder":"H1","reviewer":"Demo","observed":"18","uncertainty":"0.02","limit":"0.10"}[key]
	method.select(3)
	unconfirm()
	toggle_confirm()

func unconfirm():
	confirmed=false
	confirm.text="Confirm link and reference"
	view.app.paint(confirm,false)

func toggle_confirm():
	if confirmed:
		unconfirm()
	else:
		confirmed=true
		confirm.text="Confirmed   ·   Undo"
		view.app.segment(confirm,true)
	invalidate(false)

func change_row(_index:int):
	for key in ["observed","holder","assembly","uncertainty"]:
		edits[key].clear()
	unconfirm()
	invalidate()

func invalidate(clear_confirmation:=true):
	if clear_confirmation:
		unconfirm()
	if not result.is_empty():
		host.clear_report()
		host.body.text=original
		view.status("Inputs changed. Recheck this export before saving.",view.app.GOLD)
	result={}
	save.disabled=true

func busy(active:bool):
	for control in [host.back,host.open_button,host.apply_button,demo,confirm,method,row,run]:
		control.disabled=active
	for edit in edits.values():
		edit.editable=not active

func check_change():
	if not visible or view.reader.pid>0:
		return
	invalidate(false)
	var request:={"row":row.selected+1,"digest":digest,"method":method.get_item_text(method.selected),"confirmed":confirmed}
	for key in edits:
		request[key]=edits[key].text.strip_edges()
	view.busy(true)
	view.status("Checking document links and projection…",view.app.DIM)
	view.reader.start(view.reader.reference_path,request)

func complete(data:Dictionary):
	view.busy(false)
	result=data
	host.body.text=data.body+"\n\nSource export\n\n"+original
	host.present_report(data)
	host.body.scroll_vertical=0
	var prefix:="Practice only    " if data.practice else ""
	view.status(prefix+data.body.get_slice("\n",0)+"   ·   Motion unchecked.",view.app.ALERT if data.state=="changed" else view.app.GOLD)
	save.disabled=false

func current() -> bool:
	if FileAccess.get_size(view.reader.reference_path)<=view.reader.LIMIT and FileAccess.get_sha256(view.reader.reference_path)==digest:
		return true
	invalidate()
	view.status("Source changed or unavailable. Reopen the export.",view.app.ALERT)
	return false

func _process(delta:float):
	if visible and not result.is_empty():
		watch+=delta
		if watch>2:
			watch=0
			current()

func save_result():
	if result.is_empty() or not current():
		return
	var doc:Dictionary=result.duplicate(true)
	doc.version=ProjectSettings.get_setting("application/config/version")
	last_path=Review.save_new(doc,base,".qimpact",func(item): return item is Dictionary and item==doc)
	if last_path.is_empty():
		view.status("Review could not be saved. Check local storage.",view.app.ALERT)
		return
	save.disabled=true
	view.status("Saved locally   ·   "+last_path.get_file()+"   ·   Open Folder to revisit this record.",view.app.DIM)

func show_folder():
	var path:=ProjectSettings.globalize_path(base)
	if DirAccess.dir_exists_absolute(path):
		OS.shell_show_in_file_manager(path,true)
	else:
		view.status("No saved assembly reviews yet.",view.app.DIM)
