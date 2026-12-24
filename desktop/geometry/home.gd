extends VBoxContainer
## Startup and file navigation. A failed read never replaces the current part.
const Icons=preload("res://geometry/glyphs.gd")
const Solid=preload("res://geometry/solid_view.gd")
const HISTORY_LIMIT=10
var app
var view
var plate:=preload("res://geometry/new_plate.gd").new()
var history_path:=""
var recent:=[]
var busy:=false
var page:HBoxContainer
var bar:Control
var resume:Button
var quick_check:Button
var new_button:Button
var open_button:Button
var clear:Button
var examples:=[]
var note:Label
var abort:Button
var list:VBoxContainer
var drop:Button
var empty:PanelContainer
var scroll:ScrollContainer
var setup:Button
var dialog:=AcceptDialog.new()
var returned_from_part:=false
var shortcut_prefix:="Ctrl "

func command(parent:Control,title:String,icon:String,key:String,callback:Callable) -> Button:
	var b:Button=app.action(parent,title,callback)
	b.custom_minimum_size.y=46
	b.icon=Icons.get_icon(icon,21)
	b.alignment=HORIZONTAL_ALIGNMENT_LEFT
	b.add_theme_font_size_override("font_size",17)
	b.add_theme_constant_override("h_separation",10)
	b.add_theme_stylebox_override("normal",app.skin(Color.TRANSPARENT,8,10,7))
	b.add_theme_stylebox_override("hover",app.skin(Color("e8e9ed"),8,10,7))
	b.add_theme_color_override("font_color",app.INK)
	b.add_theme_color_override("icon_normal_color",app.INK)
	if not key.is_empty():
		var label:Label=app.text(b,shortcut_prefix+key,14,app.DIM)
		label.set_anchors_and_offsets_preset(PRESET_RIGHT_WIDE)
		label.offset_right=-16
		label.offset_left=-94
		label.horizontal_alignment=HORIZONTAL_ALIGNMENT_RIGHT
		label.vertical_alignment=VERTICAL_ALIGNMENT_CENTER
		label.mouse_filter=MOUSE_FILTER_IGNORE
	return b

func build(parent):
	view=parent
	app=view.app
	set_anchors_and_offsets_preset(PRESET_FULL_RECT)
	add_theme_constant_override("separation",0)
	if OS.get_name()=="macOS":
		shortcut_prefix="⌘ "
	history_path=app.setup.base+"-recent.json"
	load_history()
	bar=Control.new()
	add_child(bar)
	bar.custom_minimum_size.y=52
	bar.gui_input.connect(view.canvas.drag_window)
	page=app.row(self,0)
	page.size_flags_vertical=SIZE_EXPAND_FILL
	var rail:PanelContainer=app.frame(page,Color("f3f3f5"),26,28)
	rail.custom_minimum_size.x=310
	var side:VBoxContainer=app.column(rail,9)
	var brand:HBoxContainer=app.row(side,10)
	brand.add_child(Control.new())
	var image:=TextureRect.new()
	brand.add_child(image)
	image.texture=preload("res://cutter.svg")
	image.stretch_mode=TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	image.texture_filter=CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	image.expand_mode=TextureRect.EXPAND_IGNORE_SIZE
	image.custom_minimum_size=Vector2(49,49)
	var name_label:Label=app.text(brand,"QCAM",35,Color("101114"))
	var weight:=FontVariation.new()
	weight.base_font=app.theme.default_font
	weight.variation_embolden=1.3
	weight.spacing_glyph=-1
	name_label.add_theme_font_override("font",weight)
	name_label.vertical_alignment=VERTICAL_ALIGNMENT_CENTER
	spacer(side,20)
	new_button=command(side,"New","plus","N",new_part)
	open_button=command(side,"Open…","folder","O",view.choose)
	resume=command(side,"Resume","cube","",resume_part)
	resume.clip_text=true
	resume.text_overrun_behavior=TextServer.OVERRUN_TRIM_ELLIPSIS
	var flex:=Control.new()
	side.add_child(flex)
	flex.size_flags_vertical=SIZE_EXPAND_FILL
	setup=command(side,"Local reader","detail","",setup_help)
	var build_info:Label=app.text(side,"   Beta   "+str(ProjectSettings.get_setting("application/config/version")),14,app.DIM)
	build_info.mouse_filter=MOUSE_FILTER_IGNORE
	var content:PanelContainer=app.frame(page,Color.WHITE,48,30)
	content.size_flags_horizontal=SIZE_EXPAND_FILL
	var body:VBoxContainer=app.column(content,18)
	var header:HBoxContainer=app.row(body)
	app.text(header,"Recent",28)
	app.gap(header)
	clear=app.action(header,"Clear recent",clear_history)
	clear.tooltip_text="Remove saved paths and pins from this Mac or PC. Files stay on disk."
	empty=app.frame(body,app.DEEP,26,26)
	empty.add_theme_stylebox_override("panel",app.skin(Color("f6f7f8"),15,22,18))
	empty.size_flags_vertical=SIZE_EXPAND_FILL
	var center:=CenterContainer.new()
	empty.add_child(center)
	var prompt:VBoxContainer=app.column(center,7)
	var icon:=TextureRect.new()
	prompt.add_child(icon)
	icon.texture=Icons.get_icon("folder",36)
	icon.modulate=app.DIM
	icon.stretch_mode=TextureRect.STRETCH_KEEP_CENTERED
	app.text(prompt,"Drop a file here or choose Open",18).horizontal_alignment=HORIZONTAL_ALIGNMENT_CENTER
	app.text(prompt,"STEP, Fusion JSON, DXF, STL and more",15,app.DIM).horizontal_alignment=HORIZONTAL_ALIGNMENT_CENTER
	drop=app.action(empty,"",view.choose)
	drop.accessibility_name="Open file"
	for state in ["normal","hover","pressed","disabled"]:
		var style:StyleBoxFlat=app.skin(Color.TRANSPARENT,12,0,0)
		if state in ["hover","pressed"]:
			style.set_border_width_all(2)
			style.border_color=app.GREEN
		drop.add_theme_stylebox_override(state,style)
	scroll=ScrollContainer.new()
	body.add_child(scroll)
	scroll.size_flags_vertical=SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode=ScrollContainer.SCROLL_MODE_DISABLED
	scroll.follow_focus=true
	list=app.column(scroll,3)
	list.size_flags_horizontal=SIZE_EXPAND_FILL
	spacer(body,8)
	var gallery_head:HBoxContainer=app.row(body)
	app.text(gallery_head,"Examples",22)
	app.gap(gallery_head)
	quick_check=app.action(gallery_head,"Compare holders",example.bind(3))
	quick_check.icon=Icons.get_icon("mill",18)
	quick_check.tooltip_text="Open the offline clamp example at the first contact"
	quick_check.add_theme_color_override("font_color",app.GREEN)
	var gallery:HBoxContainer=app.row(body,20)
	for i in 3:
		var column:VBoxContainer=app.column(gallery,6)
		column.size_flags_horizontal=SIZE_EXPAND_FILL
		var thumb:=Control.new()
		column.add_child(thumb)
		thumb.custom_minimum_size.y=178
		var model:=Solid.new()
		thumb.add_child(model)
		model.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
		var path:String=[view.SAMPLE,view.BRIDGE,view.ISLANDS][i]
		var data:Dictionary=JSON.parse_string(FileAccess.get_file_as_string(path))
		model.display(data)
		model.highlight(data.features[1].faces if i==0 else [],data.bounds,"")
		model.lines.hide()
		model.overlay.hide()
		model.mouse_filter=MOUSE_FILTER_IGNORE
		model.zoom=0.98 if i==0 else 1.13
		model.update_view()
		var label:String=["Sensor plate","Bridge","Island pocket"][i]
		var button:Button=app.action(thumb,"",example.bind(i))
		button.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
		button.accessibility_name="Open "+label+" example"
		button.tooltip_text=["Measure slots and compare cutters","Inspect a blocked opening","Measure a gap between raised pins"][i]
		for state in ["normal","hover","pressed","disabled"]:
			var style:StyleBoxFlat=app.skin(Color.TRANSPARENT,12,0,0)
			style.set_border_width_all(2 if state=="hover" else 1)
			style.border_color=app.GREEN if state=="hover" else Color("e6e7ea")
			button.add_theme_stylebox_override(state,style)
		examples.append(button)
		app.text(column,label,17)
		app.text(column,["Tool selection","Access check","Floor clearance"][i],14,app.DIM)
	add_child(plate)
	plate.build(self)
	var foot:HBoxContainer=app.row(app.frame(self,Color("f3f3f5"),28,10),10)
	note=app.text(foot,"",15,app.DIM,true)
	note.size_flags_horizontal=SIZE_EXPAND_FILL
	abort=app.action(foot,"Cancel",cancel_load)
	abort.hide()
	add_child(dialog)
	dialog.title="Local geometry reader"
	dialog.dialog_autowrap=true
	view.reader.failed.connect(failed)
	visibility_changed.connect(update_chrome)
	refresh()
	update_chrome()

func spacer(parent:Control,height:float):
	var gap:=Control.new()
	gap.custom_minimum_size.y=height
	parent.add_child(gap)

func _draw():
	draw_rect(Rect2(Vector2.ZERO,size),Color("f3f3f5"))

func update_chrome():
	if visible and OS.get_name()=="macOS" and DisplayServer.get_name()!="headless":
		get_window().extend_to_title=true
		get_window().keep_title_visible=false

func setup_help():
	var found:=FileAccess.file_exists(view.reader.interpreter())
	var cmd:String=view.reader.setup_command()
	dialog.dialog_text=("Local reader found." if found else "Saving a new STEP solid or opening external files needs the local reader.")+"\n\nRun this once in the extracted QCAM folder with CPython 3.9–3.12.\n\n"+cmd+"\n\nRun again to retry. Add --check to verify installation or --pdf for PDF text. Examples work offline."
	dialog.popup_centered(Vector2i(470,285))

func refresh():
	resume.visible=not view.part.is_empty() or view.reference.visible
	var active_name:String=view.reference.title.text if view.reference.visible else view.title.text
	resume.text="Resume  "+active_name.get_basename()
	resume.tooltip_text="Resume "+active_name
	setup.text="Local reader found" if FileAccess.file_exists(view.reader.interpreter()) else "Set up local reader"
	empty.visible=recent.is_empty()
	scroll.visible=not empty.visible
	clear.visible=scroll.visible
	for child in list.get_children():
		child.free()
	for item in recent:
		var line:HBoxContainer=app.row(list,4)
		var path:String=item.path
		var open:Button=app.action(line,path.get_file(),load_file.bind(path))
		open.clip_text=true
		open.size_flags_horizontal=SIZE_EXPAND_FILL
		open.custom_minimum_size.y=51
		open.alignment=HORIZONTAL_ALIGNMENT_LEFT
		open.icon=Icons.get_icon("cube" if path.get_extension().to_lower() in ["stp","step","qsweep","stl"] else "sheet",21)
		open.add_theme_font_size_override("font_size",16)
		open.add_theme_color_override("font_color",app.INK)
		open.tooltip_text=path
		var where:Label=app.text(line,path.get_base_dir().get_file(),14,app.DIM)
		where.custom_minimum_size.x=160
		where.clip_text=true
		where.mouse_filter=MOUSE_FILTER_PASS
		where.tooltip_text=path
		var pin:Button=app.action(line,"",pin_file.bind(path))
		pin.icon=Icons.get_icon("pin",18)
		pin.tooltip_text="Unpin" if item.pinned else "Pin"
		pin.accessibility_name=pin.tooltip_text+" "+path.get_file()
		pin.add_theme_color_override("icon_normal_color",app.GREEN if item.pinned else Color("92959b"))
		if item.pinned:
			pin.add_theme_stylebox_override("normal",app.skin(Color("e4f2ed"),8,10,7))
		var remove:Button=app.action(line,"",remove_file.bind(path))
		remove.icon=Icons.get_icon("close",17)
		remove.tooltip_text="Remove from Recent"
		remove.accessibility_name=remove.tooltip_text+" "+path.get_file()
	message("Recent file paths stay on this computer." if recent.size() else "")

func message(text:String,error:=false):
	note.text=text
	note.add_theme_color_override("font_color",app.ALERT if error else app.DIM)

func load_history():
	recent=[]
	if not FileAccess.file_exists(history_path) or FileAccess.get_size(history_path)>131072:
		return
	var data:Variant=JSON.parse_string(FileAccess.get_file_as_string(history_path))
	if not data is Array:
		return
	var seen:={}
	for item in data:
		if not item is Dictionary or not item.get("path") is String or not item.get("pinned") is bool:
			continue
		var path:String=item.path
		if not path.is_absolute_path() or path.contains("://") or path.length()>4096 or path!=path.strip_escapes() or seen.has(path):
			continue
		if path.get_extension().to_lower() not in view.reader.REFERENCES+["step","stp","qsweep"]:
			continue
		seen[path]=true
		recent.append({"path":path,"pinned":item.pinned})
		if recent.size()==HISTORY_LIMIT:
			break

func persist():
	recent=recent.filter(func(item): return item.pinned)+recent.filter(func(item): return not item.pinned)
	recent.resize(mini(recent.size(),HISTORY_LIMIT))
	if recent.is_empty():
		if FileAccess.file_exists(history_path) and DirAccess.remove_absolute(ProjectSettings.globalize_path(history_path))!=OK:
			message("Could not clear the saved recent paths.",true)
		return
	var file:=FileAccess.open(history_path,FileAccess.WRITE)
	if file:
		file.store_string(JSON.stringify(recent))
		file.close()
	else:
		message("Could not store the recent paths.",true)

func remember(path:String):
	if not path.is_absolute_path() or path.contains("://") or path!=path.strip_escapes() or path.length()>4096:
		return
	var pinned:=false
	for item in recent:
		if item.path==path:
			pinned=item.pinned
			recent.erase(item)
			break
	recent.push_front({"path":path,"pinned":pinned})
	persist()

func clear_history():
	if busy:
		return
	recent.clear()
	view.suite.files.clear()
	view.suite.sync()
	refresh()
	persist()

func pin_file(path:String):
	if busy:
		return
	for item in recent:
		if item.path==path:
			item.pinned=not item.pinned
	persist()
	refresh.call_deferred()

func remove_file(path:String):
	if busy:
		return
	recent=recent.filter(func(item): return item.path!=path)
	view.suite.files.erase(path)
	view.suite.sync()
	persist()
	refresh.call_deferred()

func start():
	if view.reader.pid>0 or busy:
		return
	view.motion.pause()
	view.canvas.agent.end_session()
	view.hide()
	show()
	page.show()
	plate.hide()
	refresh()

func new_part():
	if busy or view.reader.pid>0:
		return
	returned_from_part=not visible
	start()
	page.hide()
	message("")
	plate.start()

func cancel_new():
	if busy:
		return
	if returned_from_part:
		resume_part()
	else:
		start()

func resume_part():
	if busy or not resume.visible:
		return
	hide()
	view.show()
	view.canvas.sync_window()
	view.scene.update_view()

func example(i:int):
	if busy or not visible or i<0 or i>=4:
		return
	if view.reference.visible:
		view.reference.leave()
	hide()
	view.show()
	view.suite.hide()
	if i==3:
		view.tool_check()
	else:
		view.pick_example(i)
	view.canvas.sync_window()

func freeze(active:bool):
	busy=active
	abort.visible=active and not view.reader.creating
	for button in examples+[quick_check,drop,open_button,new_button,clear,resume,setup]:
		button.disabled=active
	scroll.process_mode=PROCESS_MODE_DISABLED if active else PROCESS_MODE_INHERIT
	if plate.visible:
		plate.freeze(active)

func load_file(path:String,request:Dictionary={}):
	if not visible or busy:
		return
	if request.is_empty() and not FileAccess.file_exists(path):
		message("Could not find "+path.get_file()+". Open its new location or remove it from Recent.",true)
		return
	freeze(true)
	abort.visible=request.is_empty()
	message(("Opening " if request.is_empty() else "Creating ")+path.get_file()+"…")
	view.reader.start(path,request)

func finish():
	if not visible:
		return
	freeze(false)
	view.suite.review.leave()
	if view.planner.visible:
		view.planner.leave()
	view.cutters.leave()
	if view.reference.visible:
		view.reference.leave()
	hide()
	view.show()
	view.suite.hide()
	view.canvas.sync_window()

func failed(reason:String):
	if busy:
		freeze(false)
		message(reason,true)

func cancel_load():
	if busy and not view.reader.creating:
		view.reader.cancel()
		freeze(false)
		message("Open canceled.")

func shortcut(event:InputEventKey):
	if event.keycode==KEY_ESCAPE:
		if busy:
			cancel_load()
		elif plate.visible:
			cancel_new()
		else:
			resume_part()
	elif event.is_command_or_control_pressed() and event.keycode==KEY_S and plate.visible and not busy:
		plate.choose()
