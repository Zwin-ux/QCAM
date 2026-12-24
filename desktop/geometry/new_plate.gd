extends HBoxContainer
## The preview is a dimension-driven sketch. Only the re-read STEP enters inspection.
var home
var app
var preview:=preload("res://geometry/solid_view.gd").new()
var base:=CSGBox3D.new()
var slot:=CSGPolygon3D.new()
var edits:=[]
var section:VBoxContainer
var choices:=[]
var save:Button
var reset:Button
var back:Button
var hint:Label
var dimensions:=[]
var slotted:=false
var picker:=FileDialog.new()
const DEFAULTS=[100,60,14,40,10,7]

func build(parent):
	home=parent
	app=home.app
	hide()
	size_flags_vertical=SIZE_EXPAND_FILL
	add_theme_constant_override("separation",0)
	var space:=Control.new()
	add_child(space)
	space.size_flags_horizontal=SIZE_EXPAND_FILL
	space.add_child(preview)
	preview.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
	preview.orbit_only=true
	preview.selection_visible=false
	preview.port.add_child(base)
	base.add_child(slot)
	base.material=preview.metal
	slot.material=preview.metal
	slot.operation=CSGShape3D.OPERATION_SUBTRACTION
	slot.rotation.x=-PI/2
	preview.preset(0)
	var side:PanelContainer=app.frame(self,app.PANEL,30,28)
	side.custom_minimum_size.x=390
	var stack:VBoxContainer=app.column(side,14)
	var top:HBoxContainer=app.row(stack)
	app.text(top,"New part",26)
	app.gap(top)
	back=app.action(top,"Cancel",home.cancel_new)
	var strip:HBoxContainer=app.row(app.frame(stack,app.RAISED,3,3),2)
	for i in 2:
		var b:Button=app.action(strip,["Blank plate","Slotted plate"][i],select.bind(i==1))
		b.size_flags_horizontal=SIZE_EXPAND_FILL
		choices.append(b)
	app.text(stack,"Plate dimensions",17)
	for i in 6:
		if i==3:
			section=app.column(stack,10)
			app.text(section,"Centered slot",17)
		var line:HBoxContainer=app.row(section if i>=3 else stack,10)
		app.text(line,["Length","Width","Thickness","Length","Width","Depth"][i],16,app.DIM)
		app.gap(line)
		var edit:LineEdit=app.editor(line)
		edit.custom_minimum_size.x=110
		edit.alignment=HORIZONTAL_ALIGNMENT_RIGHT
		edit.max_length=12
		edit.accessibility_name=("Slot " if i>=3 else "Plate ")+line.get_child(0).text+" in millimetres"
		edit.text_changed.connect(func(_v): update())
		edit.text_submitted.connect(func(_v): edit.release_focus())
		edits.append(edit)
		app.text(line,"mm",15,app.DIM)
	var flex:=Control.new()
	flex.size_flags_vertical=SIZE_EXPAND_FILL
	stack.add_child(flex)
	hint=app.text(stack,"",15,app.DIM,true)
	hint.custom_minimum_size.x=315
	reset=app.action(stack,"Reset dimensions",defaults)
	save=app.action(stack,"Save STEP and open…",choose,true)
	save.custom_minimum_size.y=44
	add_child(picker)
	picker.access=FileDialog.ACCESS_FILESYSTEM
	picker.file_mode=FileDialog.FILE_MODE_SAVE_FILE
	picker.use_native_dialog=true
	picker.filters=PackedStringArray(["*.step,*.stp ; STEP solid"])
	picker.file_selected.connect(create_part)

func defaults():
	for i in 6:
		edits[i].text=str(DEFAULTS[i])
	preview.preset(0)
	update()

func start():
	show()
	slotted=false
	defaults()
	select(false)
	edits[0].grab_focus()
	edits[0].select_all()

func select(with_slot:bool):
	slotted=with_slot
	section.visible=slotted
	app.segment(choices[0],not slotted)
	app.segment(choices[1],slotted)
	update()

func issue() -> String:
	dimensions=[]
	for i in (6 if slotted else 3):
		var value:String=edits[i].text.strip_edges()
		if not value.is_valid_float() or not is_finite(value.to_float()) or value.to_float()<0.1 or value.to_float()>2000:
			return "Enter dimensions from 0.1 to 2,000 mm."
		dimensions.append(value.to_float())
	if slotted:
		if dimensions[3]<dimensions[4]+0.1:
			return "Slot length must exceed width by at least 0.1 mm."
		if dimensions[3]>dimensions[0]-0.2 or dimensions[4]>dimensions[1]-0.2:
			return "Leave at least 0.1 mm on each side of the slot."
		if dimensions[5]>dimensions[2]-0.1:
			return "Leave at least 0.1 mm below the slot."
	return ""

func update():
	var reason:=issue()
	save.disabled=not reason.is_empty() or home.busy
	var ready:bool=FileAccess.file_exists(home.view.reader.interpreter())
	save.text="Save STEP and open…" if ready else "Set up local reader…"
	hint.text=reason if reason else ("Drag to orbit. Save to create a STEP solid and inspect it in QCAM." if ready else "Preview offline. Saving a STEP solid requires the local reader.")
	hint.add_theme_color_override("font_color",app.ALERT if reason else app.DIM)
	base.visible=reason.is_empty()
	preview.shadow.visible=base.visible
	if base.visible:
		var span:=Vector3(dimensions[0],dimensions[2],dimensions[1])
		preview.diagonal=span.length()
		base.size=span/preview.diagonal
		preview.shadow.position=Vector3(0,-base.size.y*0.5-0.014,0)
		preview.shadow.scale=Vector3(base.size.x+0.25,1,base.size.z+0.25)
		slot.visible=slotted
		if slotted:
			var curve:=PackedVector2Array()
			var radius:float=dimensions[4]*0.5
			var offset:float=dimensions[3]*0.5-radius
			for sign_x in [1,-1]:
				for j in 49:
					var angle:=PI*j/48.0-PI*0.5
					curve.append(Vector2(offset+radius*cos(angle),radius*sin(angle))*sign_x/preview.diagonal)
			slot.polygon=curve
			slot.position.y=base.size.y/2+0.01
			slot.depth=dimensions[5]/preview.diagonal+0.01
	preview.update_view()
	preview.update_view.call_deferred()

func freeze(active:bool):
	for b in choices+[save,reset,back]:
		b.disabled=active
	for edit in edits:
		edit.editable=not active
	if not active:
		update()

func choose():
	if home.busy or not issue().is_empty():
		return
	if not FileAccess.file_exists(home.view.reader.interpreter()):
		home.setup_help()
		return
	picker.current_file="Slotted plate.step" if slotted else "Plate.step"
	picker.popup_centered_ratio(0.75)

func create_part(path:String):
	if home.busy or not visible or not issue().is_empty():
		return
	home.load_file(path,{"plate":dimensions.duplicate()})
