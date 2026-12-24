extends PanelContainer
## Project navigation lives in the same window as the active part. Recent
## files are session-only paths, always read again through the local parser.
var view
var app
var stack:VBoxContainer
var review:=preload("res://geometry/part_review.gd").new()
var links:={}
var files:=[]
var recent:=[]
var last_run:=""
var identity:=""
var name_label:Label
var source_label:Label
var engine:Button
var examples_label:Label
var properties:=AcceptDialog.new()
var reader_help:=AcceptDialog.new()
var draft:={}
var last_motion:={}
var last_title:=""
var changes:=AcceptDialog.new()
var diff_text:=TextEdit.new()

func link(key:String,label:String,icon:String,callback:Callable) -> Button:
	var b:Button=app.action(stack,label,callback)
	b.icon=view.Icons.get_icon(icon,19)
	b.alignment=HORIZONTAL_ALIGNMENT_LEFT
	b.clip_text=true
	b.custom_minimum_size.y=37
	b.add_theme_color_override("font_color",app.INK)
	b.add_theme_constant_override("h_separation",11)
	b.add_theme_stylebox_override("normal",app.skin(Color.TRANSPARENT,8,11,7))
	b.add_theme_stylebox_override("hover",app.skin(Color("e1e2e6"),8,11,7))
	links[key]=b
	return b

func section(label:String):
	var l:Label=app.text(stack,label,14,app.DIM)
	l.custom_minimum_size.y=35
	l.vertical_alignment=VERTICAL_ALIGNMENT_CENTER
	l.add_theme_stylebox_override("normal",app.skin(Color.TRANSPARENT,0,10,2))
	l.clip_text=true
	return l

func build(owner,workspace,panel):
	view=owner
	app=view.app
	hide()
	custom_minimum_size.x=228
	add_theme_stylebox_override("panel",app.skin(Color("ececef"),0,12,12))
	stack=app.column(self,3)
	name_label=section("Project")
	link("model","3D model","cube",inspect)
	link("properties","Part properties…","detail",show_properties)
	link("drawing","Drawing","ruler",review.enter.bind(true))
	link("features","Features & faces","work",details)
	link("coverage","Tool coverage","mill",review.enter.bind(false))
	link("plan","Slot setup","slot",plan)
	link("replay","Replay path","play",replay)
	source_label=section("Files")
	link("open","Open file…","folder",view.choose)
	for i in 3:
		recent.append(link("file"+str(i),"","detail",reopen.bind(i)))
	link("diff","Library changes","edges",show_changes)
	examples_label=section("Examples")
	view.canvas.demo_button=link("tool","Holder contact","play",view.tool_check)
	link("practice","Repeat job","mill",view.repeat_job)
	link("islands","Island pocket","pocket",view.islands)
	link("plate","Sensor plate","cube",view.sample)
	var flex:=Control.new()
	stack.add_child(flex)
	flex.size_flags_vertical=SIZE_EXPAND_FILL
	engine=link("engine","Reader setup","detail",reader_help.popup_centered.bind(Vector2i(460,210)))
	add_child(properties)
	properties.title="Part properties"
	properties.dialog_autowrap=true
	properties.add_button("Copy details",true,"copy")
	properties.custom_action.connect(func(action):
		if action=="copy":
			DisplayServer.clipboard_set(properties.dialog_text)
	)
	add_child(reader_help)
	reader_help.title="Local file reader"
	reader_help.dialog_autowrap=true
	add_child(changes)
	changes.title="Library changes"
	changes.add_child(diff_text)
	diff_text.editable=false
	diff_text.wrap_mode=TextEdit.LINE_WRAPPING_BOUNDARY
	panel.add_child(review)
	review.build(view,workspace)
	for node in [view.cutters,view.planner,view.motion,review,review.sheet]:
		node.visibility_changed.connect(sync,CONNECT_DEFERRED)
	view.reader.previewed.connect(func(_data,_name): remember(view.reader.reference_path))
	sync()

func from_disk() -> bool:
	return str(view.part.get("step_source","")).is_absolute_path() and view.part.has("step_id")

func part_details() -> String:
	if not from_disk():
		return ""
	var p:Dictionary=view.part
	var file:String=str(p.step_source).get_file().strip_escapes()
	return "%s\n\nSource unit    %s\nXYZ extents    %s mm\nSolid volume    %s mm³\n%d faces    ·    %d recognized features\n\nSTEP SHA-256 at import\n%s"%[
		file,p.units,view.dims(p.size),view.mm(p.volume),p.faces.size(),p.features.size(),p.step_id]

func show_properties():
	if not from_disk() or view.reader.pid>0:
		return
	properties.dialog_text=part_details()
	properties.popup_centered(Vector2i(620,320))

func toggle():
	visible=not visible
	sync()
	if visible:
		links.model.grab_focus()
	else:
		view.canvas.sidebar.grab_focus()

func remember(path:String):
	if not path.is_absolute_path() or (view.practice_file and path==view.practice_file.get_path_absolute()):
		return
	view.home.remember(path)
	files.erase(path)
	files.push_front(path)
	files.resize(mini(3,files.size()))
	sync()

func reopen(i:int):
	if i<files.size() and view.reader.pid<=0:
		view.import_part(files[i])

func sync():
	if not is_node_ready() or not engine:
		return
	name_label.text=view.title.text.split("   ·   ")[0] if not view.title.text.is_empty() else "Project"
	name_label.tooltip_text=name_label.text
	source_label.text="Files this session" if files.size()>0 else "Files"
	var state:="model"
	if review.visible: state="drawing" if review.sheet.visible else "coverage"
	elif view.motion.visible: state="replay"
	elif view.planner.visible: state="plan"
	elif view.cutters.visible: state="coverage"
	elif view.canvas.detailed: state="features"
	var active:bool=view.reader.pid>0 or view.canvas.busy
	for key in links:
		var b:Button=links[key]
		b.disabled=active
		b.add_theme_stylebox_override("normal",app.skin(Color("ffffff") if state==key else Color.TRANSPARENT,8,11,7))
	var live:=from_disk()
	examples_label.visible=not live
	for key in ["tool","practice","islands"]:
		links[key].visible=not live
	links.properties.visible=live
	links.plan.visible=not live or (view.planner.available() and not view.motion.visible and (not view.canvas.dismissed or review.visible))
	links.plan.disabled=active or not view.planner.available() or view.motion.visible
	links.plan.tooltip_text="Select a supported top slot in the model to set up a path."
	links.replay.visible=view.motion.visible or not last_motion.is_empty()
	links.replay.text="Replay path" if view.motion.visible else "Last simulation"
	links.tool.disabled=active or not view.canvas.agent.folder.is_empty()
	view.canvas.adapt_dock()
	links.diff.visible=not review.changes.is_empty() and not view.cutters.rejected
	links.plate.visible=not live and (view.part.get("step_source")!=":sample:" or view.motion.visible or view.part.has("stock_box"))
	for i in recent.size():
		recent[i].visible=i<files.size()
		if i<files.size():
			recent[i].text=files[i].get_file()
			recent[i].tooltip_text=files[i]
	var ready:=FileAccess.file_exists(view.reader.interpreter())
	engine.text="File support"
	engine.tooltip_text="Local reader installed" if ready else "Set up the local file reader"
	reader_help.dialog_text="The bundled examples work offline. For external geometry use CPython 3.9–3.12. From the extracted folder run\n\n"+("py -3.11" if OS.get_name()=="Windows" else "python3")+" scripts/setup_geometry.py\n\nSetup downloads the reader. Add --pdf for PDF text."
	links.practice.disabled=active or not ready
	links.practice.tooltip_text="Requires the local reader." if not ready else "Review a practice assembly change."

func inspect():
	if view.reader.pid>0:
		return
	review.leave()
	view.cutters.leave()
	if view.planner.visible:
		remember_draft()
		view.planner.leave()
	if view.motion.visible:
		view.motion.inspect()
	view.canvas.detailed=false
	view.canvas.dismissed=false
	view.canvas.sync()
	sync()

func details():
	inspect()
	view.canvas.toggle_inspector()
	sync()

func plan():
	if view.planner.visible or view.motion.visible:
		return
	review.leave()
	view.planner.open()

func replay():
	if not view.motion.visible and not last_motion.is_empty() and not view.cutters.rejected:
		view.display(last_motion.duplicate(),last_title)
		view.status("Last simulation from this session. Recheck changed inputs in CAM.",app.DIM)
	if view.motion.visible:
		view.motion.toggle_play()

func invalidate():
	last_run=""
	last_motion={}
	last_title=""
	sync()

func remember_draft():
	var p=view.planner
	draft={"slot":p.slot,"fields":{},"fixture":p.fixture.text,"source":view.cutters.source,"row":p.rows.current}
	for key in p.edits:
		draft.fields[key]=p.edits[key].text

func restore_draft(restore_tool:bool):
	var p=view.planner
	if draft.get("slot",-1)!=p.slot:
		return
	p.fixture.text=draft.fixture
	for key in p.edits:
		p.edits[key].text=draft.fields[key]
	if restore_tool and draft.source==view.cutters.source and draft.row>=0 and draft.row<p.rows.item_count:
		p.rows.focus_row(draft.row)

func changed_part(data:Dictionary):
	review.leave()
	if not data.has("plan") and (not view.part.has("plan") or data.get("step_id")!=identity):
		review.sheet.datum=-1
	review.sheet.drawing_lines.clear()
	review.sheet.pins.clear()
	draft={}
	var id:String=data.get("step_id","")
	if id=="" or identity!=id or not view.part.has("motion"):
		invalidate()
	if not data.has("plan") and (identity!=id or not view.part.has("motion") or data.has("motion")):
		for t in view.cutters.tools:
			t.erase("measured_text")
			t.confirmed=false
	identity=id
	if data.has("plan"):
		last_motion=data.duplicate()
		last_title=data.motion.part+"   ·   Slot roughing"
		var run:Dictionary=data.motion
		var hit:Variant=run.moves.back().hit
		var result:String="%d moves checked, no modeled conflict"%run.count if hit==null else "%s contact on move %d. Later motion unchecked."%[hit.component,run.moves.size()]
		last_run="Slot at XYZ %s mm · T%d · %s · %s · %s"%[view.dims(data.features[int(data.plan.slot)].center,", "),data.plan.number,data.plan_source.get_file(),"Bundled" if data.cached_plan else "Local",result]

func snapshot(tools:Array) -> Dictionary:
	var values:={}
	for t in tools:
		if t.get("tool_number")!=null and t.tool_number>0 and not t.repeated:
			values[int(t.tool_number)]=[t.d,t.flute,t.plan,t.overall]
	return values

func library_changed(before:Dictionary,old_name:String):
	draft={}
	invalidate()
	review.changes.clear()
	var after:=snapshot(view.cutters.tools)
	if not before.is_empty():
		review.changes.append(old_name.get_file()+" → "+view.cutters.source.get_file())
		for n in before:
			if not after.has(n):
				review.changes.append("T%d   no unique row in new library"%n)
				continue
			for i in 4:
				if absf(before[n][i]-after[n][i])>0.00001:
					review.changes.append("T%d   %s   %s → %s mm"%[n,["diameter","flute","projection","overall"][i],view.mm(before[n][i]),view.mm(after[n][i])])
		for n in after:
			if not before.has(n):
				review.changes.append("T%d   new unique row"%n)
		if review.changes.size()==1:
			review.changes.append("No difference in compared dimensions.")
	review.refresh()
	sync()

func show_changes():
	diff_text.text="By unique tool number only. Physical identity and holder unchecked.\n\n"+"\n".join(review.changes)
	changes.popup_centered(Vector2i(490,450))
