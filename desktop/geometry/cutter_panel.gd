extends VBoxContainer
## Session-only tool comparison for the selected STEP feature.
const Screen = preload("res://geometry/cutter_screen.gd")
const Shop = preload("res://workshop.gd")
const Tools = preload("res://tools.gd")
const DEMO := "res://geometry/sample-library.json"
var view
var app
var tools:=[]
var source:=""
var rejected:=false
var skipped:=0
var reasons:=""
var mode:="auto"
var feature_name:Label
var geometry:Label
var origin:Label
var omissions:Button
var reset_tools:Button
var use_shop:Button
var summary:Label
var verdict:Label
var explanation:Label
var identify:Label
var columns:=[]
var confirm:Button
var plan_button:Button
var measured:LineEdit
var rows:=preload("res://geometry/check_table.gd").new()
var file:=FileDialog.new()
var info:=AcceptDialog.new()
var spec:={}
var result:={}
var current:=-1
var feature:={}
var inspection_status:=""
var status_tint:Color

func build(parent):
	view=parent
	app=view.app
	hide()
	add_theme_constant_override("separation",8)
	var nav:HBoxContainer=app.row(self,5)
	app.action(nav,"‹  Features",leave)
	app.gap(nav)
	app.action(nav,"Previous",move_feature.bind(-1))
	app.action(nav,"Next",move_feature.bind(1))
	feature_name=app.text(self,"",21,app.INK,true)
	geometry=app.text(self,"",15,app.DIM,true)
	var bar:HBoxContainer=app.row(self,4)
	app.action(bar,"Open library…",choose).icon=view.Icons.get_icon("folder")
	reset_tools=app.action(bar,"Reset",sample)
	reset_tools.tooltip_text="Restore the built-in tool library"
	use_shop=app.action(bar,"Workshop",workshop)
	use_shop.tooltip_text="Use the current workshop library without fixture measurements"
	var label:HBoxContainer=app.row(self,4)
	origin=app.text(label,"",15,app.DIM)
	origin.clip_text=true
	origin.size_flags_horizontal=SIZE_EXPAND_FILL
	omissions=app.action(label,"",show_omissions)
	summary=app.text(self,"",14,app.DIM,true)
	add_child(rows)
	rows.build(app)
	rows.picked.connect(select)
	rows.item_activated.connect(func(): view.scene.detail())
	rows.custom_minimum_size.y=110
	var details:VBoxContainer=app.column(self,7)
	details.custom_minimum_size.y=258
	var line:HBoxContainer=app.row(details)
	verdict=app.text(line,"",19)
	app.gap(line)
	identify=app.text(line,"",15,app.DIM)
	var inset:PanelContainer=app.frame(details,app.DEEP)
	inset.add_theme_stylebox_override("panel",app.skin(app.DEEP,10,12,11))
	var matrix:VBoxContainer=app.column(inset,7)
	for key in ["mm","Diameter","Flute length","Planned reach"]:
		var values:HBoxContainer=app.row(matrix,4)
		var attr:Label=app.text(values,key,14,app.DIM)
		attr.size_flags_horizontal=SIZE_EXPAND_FILL
		var amount:Label=app.text(values,"Tool" if key=="mm" else "",14,app.INK)
		var need:Label=app.text(values,"Rule" if key=="mm" else "",14,app.INK)
		for cell in [amount,need]:
			cell.custom_minimum_size.x=94
			cell.clip_text=true
			cell.horizontal_alignment=HORIZONTAL_ALIGNMENT_RIGHT
		if key!="mm":
			columns.append([amount,need])
	var measurement:HBoxContainer=app.row(details,6)
	app.text(measurement,"Measured reach",15,app.INK)
	app.gap(measurement)
	measured=app.editor(measurement)
	measured.placeholder_text="Optional"
	measured.tooltip_text="Tip to holder nose in mm. Clear to compare library dimensions only."
	measured.custom_minimum_size.x=108
	measured.max_length=15
	measured.alignment=HORIZONTAL_ALIGNMENT_RIGHT
	measured.text_changed.connect(update_measurement)
	measured.text_submitted.connect(func(_text): measured.release_focus())
	app.text(measurement,"mm",14,app.DIM)
	explanation=app.text(details,"",15,app.DIM,true)
	confirm=app.action(details,"",verify)
	plan_button=app.action(details,"Plan slot with this cutter",func(): view.planner.open(),true)
	app.text(self,"Dimensions only. No machining approval.",14,app.DIM)
	add_child(file)
	file.access=FileDialog.ACCESS_FILESYSTEM
	file.file_mode=FileDialog.FILE_MODE_OPEN_FILE
	file.use_native_dialog=true
	file.filters=PackedStringArray(["*.json,*.JSON ; Fusion tool library"])
	file.file_selected.connect(import_json)
	add_child(info)
	info.title="Rows skipped on import"
	info.dialog_autowrap=true

func show_omissions():
	info.dialog_text=reasons if not reasons.is_empty() else "The workshop snapshot keeps only the skipped count. Import the original JSON for details."
	info.popup_centered(Vector2i(550,320))

func choose():
	if view.reader.pid<=0:
		file.popup_centered_ratio(0.7)

func import_json(path:String):
	if view.reader.pid>0:
		return
	if not path.is_absolute_path() or path.get_extension().to_lower()!="json":
		reject("Choose a tool library exported from Fusion (.json).")
		return
	load_doc(Shop.read_json(path),path.get_file(),"file")

func reject(reason:String):
	rejected=true
	view.suite.invalidate()
	view.suite.review.refresh()
	view.suite.sync()
	reset_tools.show()
	origin.text="Previous · "+source
	view.status("Library unchanged. "+reason+"   Still using "+source+".",app.ALERT)

func load_doc(doc,title:String,new_mode:String):
	var skips:={}
	var parsed:=Tools.parse_library(doc,skips)
	if parsed.is_empty():
		var why:=Tools.skip_summary(skips).replace("\n","   ·   ")
		reject("No supported flat end mills. "+why if why else "Expected a tool library (.json) up to 16 MiB and 5,000 rows.")
		return
	var before:Dictionary=view.suite.snapshot(tools)
	var old_name:=source
	rejected=false
	mode=new_mode
	source=title
	tools=parsed
	reasons=Tools.skip_summary(skips)
	skipped=doc.data.size()-tools.size()
	view.suite.library_changed(before,old_name)
	refresh()

func sample():
	load_doc(Shop.read_json(DEMO),"Built-in tools","sample")

func workshop():
	if app.example:
		return
	var before:Dictionary=view.suite.snapshot(tools)
	var old_name:=source
	rejected=false
	mode="workshop"
	source="Workshop · "+app.shop_title.text
	# Never inherit the fixture's stickout, holder or confirmation state.
	tools=app.tools.duplicate(true)
	for tool in tools:
		tool.stick=0.0
		tool.holder=0.0
		tool.confirmed=false
		tool.erase("measured_text")
	skipped=app.omitted
	reasons=app.omissions
	view.suite.library_changed(before,old_name)
	refresh()

func sync():
	use_shop.visible=not app.example
	if mode in ["auto","workshop"]:
		if not app.example:
			workshop()
		elif mode=="workshop":
			mode="auto"
			tools=[]
			source=""
			skipped=0
			reasons=""
			leave()
	if mode=="auto" and tools.is_empty():
		load_doc(Shop.read_json(DEMO),"Built-in tools","auto")

func open():
	view.suite.review.leave()
	if view.surfaces or view.selected<0 or view.reader.pid>0 or tools.is_empty():
		return
	if not view.measurements.toggled.is_empty():
		view.select(view.selected)
	if not visible:
		inspection_status=view.message.text
		status_tint=view.message.get_theme_color("font_color")
	view.inspector.hide()
	view.canvas.sync()
	show()
	refresh()
	rows.grab_focus()

func leave():
	if not visible:
		return
	hide()
	view.inspector.show()
	view.canvas.sync()
	view.scene.set_cutter(0,Color.WHITE)
	view.status(inspection_status,status_tint)
	if view.canvas.detailed:
		view.items.grab_focus()

func move_feature(offset:int):
	if view.reader.pid<=0:
		view.select(posmod(view.selected+offset,view.part.features.size()))

func feature_changed():
	if view.surfaces or view.selected<0:
		leave()
		return
	if visible:
		refresh(result.rows[current].index if current>=0 else -1)

func refresh(keep_index:=-1):
	if not visible or view.selected<0 or view.surfaces:
		return
	feature=view.part.features[view.selected]
	spec=Screen.requirements(view.part,feature)
	result=Screen.compare(tools,spec)
	feature_name.text=view.heading.text+"    ·    "+view.short_size(feature)+" mm"
	geometry.text=("Depth  "+view.mm(feature.depth)+" mm" if feature.kind!="Bore segment" else "Wall span  "+view.mm(feature.depth)+" mm")
	if not spec.basis.is_empty():
		geometry.text+="    ·    "+spec.basis
	reset_tools.visible=rejected or not mode in ["sample","auto"]
	origin.text=("Previous · " if rejected else "")+source
	origin.tooltip_text=source
	omissions.text="%d skipped"%skipped
	omissions.visible=skipped>0
	var count:="1 size match" if result.matches==1 else "%d size matches"%result.matches
	summary.text="%s    ·    %d review    ·    %d excluded"%[count,result.review,result.excluded]
	rows.reset()
	var focus:=0
	for i in result.rows.size():
		var entry:Dictionary=result.rows[i]
		var tool:Dictionary=tools[entry.index]
		var label:="%s    ·    Ø%s    ·    %s"%[tool.identity,Screen.fmt(tool.d),Screen.STATES[entry.state]]
		rows.append([tool.identity,"Ø"+Screen.fmt(tool.d),Screen.STATES[entry.state]],tint(entry.state),label+"\n"+tool.part+"\n"+entry.issue)
		if entry.index==keep_index:
			focus=i
	if not result.rows.is_empty():
		select(focus)
	if not spec.hold.is_empty():
		view.status(spec.hold,app.ALERT if spec.blocked else app.GOLD)
	else:
		view.status("Ring shows diameter only. Reach is tip to holder nose. Measurements stay with this library row for the session.",app.DIM)
	if rejected:
		view.status(spec.hold+"  Last import failed. Choose the library again to plan.",app.ALERT)

func tint(state:int) -> Color:
	return [app.GREEN,app.GOLD,app.ALERT][state]

func select(i:int):
	current=i
	rows.focus_row(i)
	var entry:Dictionary=result.rows[i]
	var tool:Dictionary=tools[entry.index]
	var color:=tint(entry.state)
	verdict.text=Screen.STATES[entry.state]
	verdict.add_theme_color_override("font_color",color)
	identify.text=tool.identity
	identify.tooltip_text=tool.part
	if measured.text!=tool.get("measured_text",""):
		measured.text=tool.get("measured_text","")
	var amounts:=[tool.d,tool.flute,tool.plan]
	var thresholds:=[spec.limit,spec.depth,spec.reach]
	for line in 3:
		var data:Label=columns[line][0]
		var rule:Label=columns[line][1]
		data.text=Screen.fmt(amounts[line])
		rule.text=(["< ","≥ ","> "][line]+Screen.fmt(thresholds[line])) if thresholds[line]>0 else "—"
		data.tooltip_text=data.text
		rule.tooltip_text=rule.text
	explanation.text=entry.issue
	confirm.visible=tool.get("unverified",false) and not tool.get("repeated",false)
	plan_button.visible=view.planner.available()
	confirm.text="Undo tip confirmation" if tool.get("confirmed",false) else "I verified a square tip and zero taper"
	view.scene.set_cutter(tool.d if spec.limit>0 else 0.0,color)

func update_measurement(value:String):
	view.suite.invalidate()
	if current<0:
		return
	var index:int=result.rows[current].index
	tools[index].measured_text=value
	refresh(index)

func verify():
	view.suite.invalidate()
	var index:int=result.rows[current].index
	var tool:Dictionary=tools[index]
	if tool.get("unverified",false) and not tool.get("repeated",false):
		tool.confirmed=not tool.confirmed
		refresh(index)
