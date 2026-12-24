extends VBoxContainer

const SAMPLE := "res://geometry/plate.qpart"
const BRIDGE := "res://geometry/bridge.qpart"
const ISLANDS := "res://geometry/islands.qpart"
const CLAMP := "res://geometry/clamp.qpart"
var motion := preload("res://geometry/motion_panel.gd").new()
var planner := preload("res://geometry/slot_panel.gd").new()
var plan_button:Button
var canvas:=preload("res://geometry/canvas_tools.gd").new()
var app
var cutters := preload("res://geometry/cutter_panel.gd").new()
var home:=preload("res://geometry/home.gd").new()
var suite:=preload("res://geometry/project_panel.gd").new()
var inspector:VBoxContainer
var compare:Button
var scene := preload("res://geometry/solid_view.gd").new()
var reader := preload("res://geometry/step_import.gd").new()
var reference := preload("res://geometry/file_review.gd").new()
var header_panel:PanelContainer
var columns:HBoxContainer
var file := FileDialog.new()
var part := {}
var title:MenuButton
var stats:Label
var message:Label
var note:Label
var heading:Label
var measurements:=preload("res://geometry/selection_sheet.gd").new()
var information:Label
var items := ItemList.new()
var tabs := []
var controls := []
var cancel:Button
var surfaces := false
var selected := -1
var lookup := {}
var number := []

const Icons=preload("res://geometry/glyphs.gd")
var practice_file:FileAccess

func toggle_edges():
	scene.lines.visible=not scene.lines.visible
	scene.update_view()

func pick_example(index:int):
	if reader.pid<=0 and index>=0 and index<5:
		[sample,bridge,islands,clamp_example,repeat_job][index].call()

func repeat_job():
	practice_file=FileAccess.create_temp(FileAccess.WRITE,"qcam-example-","json")
	if not practice_file:
		status("Cannot prepare the practice file.",app.ALERT)
		return
	practice_file.store_buffer(FileAccess.get_file_as_bytes("res://geometry/repeat-job.json"))
	practice_file.close()
	import_part(practice_file.get_path_absolute())

func build(host):
	app=host
	hide()
	set_anchors_and_offsets_preset(PRESET_FULL_RECT)
	add_theme_constant_override("separation",0)
	header_panel=app.frame(self,canvas.PAPER,0,0)
	columns=app.row(self,1)
	columns.size_flags_vertical=SIZE_EXPAND_FILL
	var workspace:=Control.new()
	columns.add_child(workspace)
	workspace.size_flags_horizontal=SIZE_EXPAND_FILL
	workspace.add_child(scene)
	scene.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
	scene.picked.connect(pick)
	var surround:PanelContainer=app.frame(columns,canvas.PAPER,16,12)
	var panel:PanelContainer=app.frame(surround,app.PANEL)
	panel.custom_minimum_size.x=394
	var right:VBoxContainer=app.column(panel,9)
	inspector=right
	panel.add_child(cutters)
	panel.add_child(motion)
	panel.add_child(planner)
	stats=app.text(right,"",19,app.INK,true)
	information=app.text(right,"",14,app.DIM,true)
	var strip:PanelContainer=app.frame(right,app.RAISED)
	strip.add_theme_stylebox_override("panel",app.skin(app.RAISED,8,3,3))
	var modes:HBoxContainer=app.row(strip,2)
	for i in 2:
		var tab:Button=app.action(modes,"",show_list.bind(i==1))
		tabs.append(tab)
		tab.size_flags_horizontal=SIZE_EXPAND_FILL
	right.add_child(items)
	style_list(items)
	items.item_selected.connect(select)
	items.item_activated.connect(func(_index): scene.detail())
	right.add_child(measurements)
	measurements.build(self)
	heading=measurements.heading
	note=app.text(right,"",14,app.GOLD,true)
	var actions:HBoxContainer=app.row(right,4)
	compare=app.action(actions,"Compare cutters",cutters.open,true)
	compare.size_flags_horizontal=SIZE_EXPAND_FILL
	compare.icon=Icons.get_icon("mill")
	compare.tooltip_text="Screen this feature against a Fusion tool library   ·   C"
	plan_button=app.action(actions,"Plan slot",planner.open,true)
	plan_button.size_flags_horizontal=SIZE_EXPAND_FILL
	plan_button.icon=Icons.get_icon("play")
	plan_button.tooltip_text="Generate a geometric roughing pass   ·   P"
	app.text(right,"Geometry only. Verify in CAM.",14,app.DIM)
	add_child(reference)
	reference.build(self)
	var footer:PanelContainer=app.frame(self,app.PANEL,20,9)
	var bottom:HBoxContainer=app.row(footer)
	message=app.text(bottom,"",15,app.DIM,true)
	message.size_flags_horizontal=SIZE_EXPAND_FILL
	cancel=app.action(bottom,"Cancel",stop)
	cancel.hide()
	add_child(file)
	file.access=FileDialog.ACCESS_FILESYSTEM
	file.file_mode=FileDialog.FILE_MODE_OPEN_FILE
	file.use_native_dialog=true
	file.filters=PackedStringArray(["*.step,*.stp,*.qsweep,*.qimpact,*.QIMPACT,*.json,*.tools,*.f3d,*.f3z,*.dxf,*.stl,*.nc,*.gcode,*.pdf,*.STEP,*.STP,*.QSWEEP,*.JSON,*.TOOLS,*.F3D,*.F3Z,*.DXF,*.STL,*.NC,*.GCODE,*.PDF ; All QCAM files"])
	file.file_selected.connect(func(path):
		if home.visible:
			home.load_file(path)
		else:
			import_part(path))
	add_child(reader)
	reader.completed.connect(loaded)
	reader.previewed.connect(reference.present)
	reader.failed.connect(error)
	cutters.build(self)
	motion.build(self)
	planner.build(self)
	add_child(canvas)
	canvas.build(self,workspace,panel,footer)
	title=canvas.file_menu
	columns.add_child(suite)
	columns.move_child(suite,0)
	suite.build(self,workspace,panel)
	app.add_child(home)
	home.build(self)
	get_window().files_dropped.connect(drop_files)

func style_list(list:ItemList):
	list.size_flags_vertical=SIZE_EXPAND_FILL
	list.fixed_column_width=318
	list.add_theme_stylebox_override("panel",app.skin(app.PANEL,6,6,8))
	list.add_theme_stylebox_override("focus",app.focus_ring())
	list.add_theme_stylebox_override("selected",app.skin(Color("d9efe9"),5,6,5))
	list.add_theme_stylebox_override("selected_focus",app.skin(Color("d9efe9"),5,6,5))
	for state in ["hovered_selected","hovered_selected_focus"]:
		list.add_theme_stylebox_override(state,app.skin(Color("bfe8df"),5,6,5))
	list.add_theme_stylebox_override("hovered",app.skin(app.RAISED,5,6,5))
	list.add_theme_color_override("font_color",app.INK)
	list.add_theme_color_override("font_hovered_color",app.INK)
	list.add_theme_color_override("font_selected_color",Color("005442"))
	list.add_theme_color_override("font_hovered_selected_color",Color("004636"))
	list.add_theme_constant_override("v_separation",15)
	list.add_theme_constant_override("h_separation",9)
	list.add_theme_constant_override("icon_margin",9)
	list.add_theme_color_override("guide_color",Color.TRANSPARENT)
	list.add_theme_font_size_override("font_size",15)

func enter():
	app.running=false
	app.update_play()
	app.workbench.hide()
	show()
	cutters.sync()
	if part.is_empty() and not reference.visible:
		home.start()
	scene.update_view()

func close_view():
	motion.pause()
	if reader.pid>0:
		stop()
	if planner.visible:
		planner.leave()
	hide()
	app.workbench.show()

func choose():
	file.popup_centered_ratio(0.75)

func drop_files(paths:PackedStringArray):
	if app.logbook.visible or reader.pid>0 or paths.is_empty():
		return
	if home.visible:
		if paths.size()!=1:
			home.message("Drop one file at a time.",true)
		elif home.plate.visible:
			home.message("Cancel the new part before opening a different file.",true)
		else:
			home.load_file(paths[0])
		return
	var ext:=paths[0].get_extension().to_lower()
	if visible and not reference.visible and ext=="json":
		# Keep the quick library drop. Operation snapshots need their own view.
		if paths.size()==1:
			var doc=preload("res://workshop.gd").read_json(paths[0])
			if doc is Dictionary and (doc.get("qcam")==2 or doc.has("operations")):
				import_part(paths[0])
				return
		if planner.visible:
			planner.leave()
		if motion.visible:
			if paths.size()!=1:
				status("Drop one Fusion library at a time.",app.ALERT)
				return
			motion.choices.import_json(paths[0])
			return
		if suite.review.visible and paths.size()==1:
			cutters.import_json(paths[0])
			return
		if paths.size()!=1 or surfaces or selected<0:
			status("Select one feature and drop a single tool library.",app.ALERT)
			return
		cutters.open()
		cutters.import_json(paths[0])
		return
	if ext not in ["step","stp","qsweep"] and ext not in reader.REFERENCES:
		if visible:
			status("Unsupported file. Use Open file… for the supported formats.",app.ALERT)
		return
	if not visible:
		enter()
	if paths.size()!=1:
		status("Drop a single file at a time.",app.ALERT)
		return
	import_part(paths[0])

func busy(active:bool):
	canvas.busy=active
	suite.sync()
	canvas.action.disabled=active
	canvas.sync()
	if reference.impact.visible:
		reference.impact.busy(active)
	cancel.visible=active
	motion.find_tools.disabled=active
	motion.choices.busy(active)
	plan_button.disabled=active
	planner.busy(active)
	compare.disabled=active
	for button in controls:
		button.disabled=active

func stop():
	reader.cancel()
	busy(false)
	status("Import canceled. Still showing "+title.text,app.DIM)

func import_part(path:String):
	suite.review.leave()
	if reader.pid>0:
		return
	if reference.visible:
		reference.leave()
	if planner.visible:
		planner.leave()
	cutters.leave()
	motion.pause()
	reference.prior_message=message.text
	reference.prior_color=message.get_theme_color("font_color")
	busy(true)
	status("Reading "+path.get_file()+" locally. Still showing "+title.text,app.GREEN)
	reader.start(path)

func status(line:String, tint:Color):
	message.add_theme_color_override("font_color",tint)
	message.text=line
	canvas.last_color=tint
	canvas.sync()

func error(reason:String):
	if home.visible:
		return
	busy(false)
	if reader.reviewing:
		status(reason,app.ALERT)
		return
	if reader.previewing and reader.title.get_extension().to_lower() in ["tools","json"]:
		cutters.rejected=true
	status(reason+"   Still showing "+title.text,app.ALERT)

func sample():
	var data:Dictionary=JSON.parse_string(FileAccess.get_file_as_string(SAMPLE))
	data.step_source=":sample:"
	display(data,"Sensor plate.step")
	select(1)
	title.tooltip_text="Sensor plate.step"
	status("Select a slot to plan a path, or drop a STEP file here.",app.DIM)

func sample_step() -> String:
	return JSON.parse_string(FileAccess.get_file_as_string(CLAMP)).demo.step

func loaded(data:Dictionary,filename:String):
	var from_home:bool=home.visible
	home.finish()
	suite.remember(reader.source)
	data.step_source=reader.source
	if data.has("motion"):
		data.step_source=reader.source.get_base_dir().path_join(data.motion.part)
	display(data,filename)
	if from_home and not data.has("motion"):
		canvas.dismiss()
		suite.show()
		suite.sync()

func bridge():
	display(JSON.parse_string(FileAccess.get_file_as_string(BRIDGE)),"Bridge")
	status("The red line shows where a vertical probe from the pocket meets the bridge. Try Front or orbit the part.",app.ALERT)

func tool_check():
	if reader.pid>0 or not canvas.agent.folder.is_empty():
		return
	suite.hide()
	clamp_example()
	motion.choices.enter()
	if motion.choices.pair.x>=0:
		motion.choices.swap()
		motion.choices.compare.grab_focus()
		scene.zoom=0.72
		scene.focus=scene.local_point([0,0,31])
		scene.update_view()

func clamp_example():
	var data:Dictionary=JSON.parse_string(FileAccess.get_file_as_string(CLAMP))
	data.step_source=":sample:"
	display(data,"Clamp")

func islands():
	display(JSON.parse_string(FileAccess.get_file_as_string(ISLANDS)),"RPTU   ·   Part 9")
	scene.preset(1)
	status("Gold marks material inside the pocket. Click a pin to inspect its height. Press C to compare cutters.",app.DIM)

func mm(value:float) -> String:
	return String.num(0.0 if absf(value)<0.00005 else value,4).trim_suffix(".0")

func dims(values:Array, separator:=" × ") -> String:
	var labels:=PackedStringArray()
	for v in values:
		labels.append(mm(v))
	return separator.join(labels)

func display(data:Dictionary,name_text:String):
	suite.changed_part(data)
	cutters.leave()
	motion.clear()
	planner.hide()
	canvas.detailed=false
	canvas.set_mode(false)
	busy(false)
	selected=-1
	part=data
	canvas.rename_document(name_text)
	suite.sync()
	stats.text=dims(part.size)+" mm"
	information.text="1 solid     %s mm³"%String.num(part.volume,2)
	tabs[0].text="Features   %d"%part.features.size()
	tabs[1].text="Faces   %d"%part.faces.size()
	lookup.clear()
	number.clear()
	var counts:={}
	for i in part.features.size():
		var feature:Dictionary=part.features[i]
		for face in feature.faces:
			lookup[int(face)]=i
		for island in feature.get("islands",[]):
			for face in island.faces:
				lookup[int(face)]=i
		counts[feature.kind]=counts.get(feature.kind,0)+1
		number.append(counts[feature.kind])
	if part.has("motion"):
		motion.open()
		return
	scene.display(part)
	show_list(part.features.is_empty())
	var summary:="Open CASCADE   ·   Source unit  %s   ·   Review unclassified geometry in Faces."%part.units
	if part.features.is_empty():
		summary="No supported features recognized. Inspect individual faces and surface measurements."
	status(summary,app.DIM)

func short_size(f:Dictionary) -> String:
	if f.get("profile")=="circular":
		return "Ø"+mm(f.width)
	if f.has("diameter"):
		return "Ø"+mm(f.diameter)
	if f.has("length"):
		return dims([f.length,f.width])
	return dims(f.span)

func obstruction(feature:Dictionary) -> Dictionary:
	for probe in feature.access:
		if probe.status=="obstruction":
			return probe
	return {}

func warnings(feature:Dictionary) -> String:
	var report:=PackedStringArray()
	for i in feature.access.size():
		var probe:Dictionary=feature.access[i]
		if probe.status=="obstruction":
			var end:="Opposite end" if i==1 else "Opening"
			report.append("%s blocked. Part surface %s mm beyond rim."%[end,mm(probe.distance)])
	report.append_array(PackedStringArray(feature.notes))
	return " ".join(report)

func show_list(as_faces:bool,index:=0):
	surfaces=as_faces
	items.clear()
	for i in 2:
		app.segment(tabs[i],surfaces==(i==1))
	if surfaces:
		for i in part.faces.size():
			var face:Dictionary=part.faces[i]
			items.add_item("  %03d     %s     ·     %s mm²"%[i+1,face.kind,mm(face.area)])
	else:
		for i in part.features.size():
			var f:Dictionary=part.features[i]
			var issue:=warnings(f)
			var mark:="   •" if not issue.is_empty() else ""
			var glyph:="slot" if f.kind=="Slot" else ("pocket" if f.kind=="Pocket" else "hole")
			items.add_item("%s %d      %s%s"%[f.kind,number[i],short_size(f),mark],Icons.get_icon(glyph))
			items.set_item_icon_modulate(i,Color("56736b"))
			if mark:
				items.set_item_tooltip(i,issue)
				items.set_item_custom_fg_color(i,app.ALERT if not obstruction(f).is_empty() else app.GOLD)
	if items.item_count:
		select(index)
	else:
		selected=-1
		plan_button.hide()
		measurements.reset()
		scene.track=[]
		note.text=""
		scene.highlight([],part.bounds,"")
		compare.hide()
		cutters.feature_changed()

func pick(id:int):
	if motion.visible or planner.visible:
		return
	if lookup.has(id) and (not surfaces or not canvas.detailed):
		if surfaces:
			show_list(false,lookup[id])
		else:
			select(lookup[id])
		var feature:Dictionary=part.features[selected]
		for island in feature.get("islands",[]):
			if PackedInt32Array(island.faces).has(id):
				var shape:="Pin Ø%s mm"%mm(island.diameter) if island.has("diameter") else "Island"
				note.text="%s    ·    %s mm above floor"%[shape,mm(island.height)]
				canvas.warning.text=note.text
				canvas.warning.show()
				canvas.card.reset_size()
				break
	elif surfaces:
		select(id)
	else:
		show_list(true,id)

func select(index:int):
	if not measurements.toggled.is_empty():
		scene.preset(0)
	selected=index
	scene.track=[]
	measurements.present(index)
	canvas.update_content()
	compare.visible=not surfaces
	plan_button.visible=planner.available()
	suite.review.update_selection()
	suite.sync()
	app.paint(compare,not plan_button.visible)
	items.select(index)
	items.ensure_current_is_visible()
	note.add_theme_color_override("font_color",app.DIM)
	if surfaces:
		var face:Dictionary=part.faces[index]
		var b:Array=face.bounds
		var midpoint:=[]
		for i in 3:
			midpoint.append((b[i]+b[i+3])*0.5)
		note.text="Part of a recognized feature." if lookup.has(index) else "Surface measurement only."
		scene.highlight([index],midpoint,"%s mm²"%mm(face.area))
		cutters.feature_changed()
		return
	var f:Dictionary=part.features[index]
	var depth:="Wall span" if f.kind=="Bore segment" else "Depth"
	var hit:=obstruction(f)
	note.text=warnings(f)
	var label:="%s   ·   %s %s mm"%[short_size(f),depth.to_lower(),mm(f.depth)]
	if f.has("islands"):
		var gap:Variant=f.get("gap")
		var gap_text:="Unavailable" if gap==null else mm(gap.distance)+" mm"
		if gap!=null:
			label="Floor gap   ·   "+gap_text
	if not hit.is_empty():
		label="Obstruction   ·   %s mm from rim"%mm(hit.distance)
		note.add_theme_color_override("font_color",app.ALERT)
	elif not note.text.is_empty():
		note.add_theme_color_override("font_color",app.GOLD)
	else:
		var rays:=0
		for check in f.access:
			rays+=int(check.rays)
		note.text=("No obstruction on %d sample lines."%rays if rays else "Opening at part bounds.")+" Tool clearance unverified."
	scene.highlight(f.faces,f.center,label,hit,f.get("islands",[]),f.get("gap"))
	cutters.feature_changed()

func shortcut(event:InputEvent):
	if event is InputEventKey and event.pressed and not event.echo:
		if reader.pid>0 and event.keycode==KEY_ESCAPE:
			stop()
			return
		if reference.visible:
			if reader.pid>0:
				return
			if event.keycode==KEY_ESCAPE:
				reference.leave()
			elif event.keycode==KEY_O and event.is_command_or_control_pressed():
				choose()
			elif event.keycode==KEY_F and reference.mesh.visible:
				reference.mesh.fit()
			return
		if event.is_command_or_control_pressed() and event.keycode==KEY_B:
			suite.toggle()
			return
		if planner.visible:
			if event.keycode==KEY_ESCAPE:
				planner.leave()
			return
		if cutters.measured.has_focus():
			if event.keycode==KEY_ESCAPE:
				cutters.measured.release_focus()
			return
		if reader.pid>0:
			return
		if event.ctrl_pressed and event.keycode==KEY_TAB and suite.files.size()>1:
			suite.reopen(1)
			return
		if suite.review.visible and not event.is_command_or_control_pressed() and event.keycode in [KEY_ESCAPE,KEY_I,KEY_C,KEY_P,KEY_T,KEY_D,KEY_F,KEY_1,KEY_2,KEY_3]:
			suite.review.leave()
			if event.keycode==KEY_ESCAPE:
				return
		match event.keycode:
			KEY_G,KEY_A:
				if not event.is_command_or_control_pressed():
					suite.review.enter(event.keycode==KEY_G)
			KEY_ESCAPE:
				if motion.choices.visible:
					motion.choices.leave()
				elif motion.visible:
					motion.inspect()
				elif cutters.visible:
					cutters.leave()
				elif canvas.detailed:
					canvas.toggle_inspector()
				else:
					canvas.dismiss()
			KEY_T:
				if not event.is_command_or_control_pressed() and reader.pid<=0:
					if motion.choices.visible:
						motion.choices.swap()
					elif part.get("step_source")==":sample:" and not motion.visible and inspector.visible and not part.has("stock_box"):
						tool_check()
			KEY_I:
				canvas.toggle_inspector()
			KEY_C:
				if not motion.visible and not event.is_command_or_control_pressed():
					cutters.open()
			KEY_P:
				if not motion.visible and not event.is_command_or_control_pressed():
					planner.open()
			KEY_R:
				if motion.visible and not event.is_command_or_control_pressed():
					motion.toggle_play()
			KEY_L:
				if motion.visible and not event.is_command_or_control_pressed():
					motion.toggle_choices()
			KEY_1: scene.preset(0)
			KEY_2: scene.preset(1)
			KEY_3: scene.preset(2)
			KEY_F: scene.fit()
			KEY_D: scene.detail()
			KEY_O:
				if event.is_command_or_control_pressed() and reader.pid<=0:
					choose()
