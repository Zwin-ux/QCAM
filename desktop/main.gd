extends Control

const Enclosure = preload("res://enclosure.gd")
const Setup = preload("res://setup.gd")
const Shop = preload("res://workshop.gd")
const Cell = preload("res://cell.gd")
const Tools = preload("res://tools.gd")
const INK := Color("202125")
const DIM := Color("5d6065")
const GREEN := Color("00795d")
const ALERT := Color("bb3926")
const GOLD := Color("905700")
const PANEL := Color("ffffff")
const RAISED := Color("eceef0")
const DEEP := Color("f5f6f7")
const LINE := Color("dedfe1")

var case_mode:=false
var part_buttons:=[]
var plate_only:=[]
var case_only:VBoxContainer
var confirm_geometry:Button
var pocket_buttons:=[]
var case_coordinates:Label
var case_legend:Label
var footer:Label
var hints:Label
var drawing := preload("res://drawing.gd").new()
var setup := Setup.new()
var machine := {}
var shop_title:Label
var decision:Label
var summary:Label
var sheet:AcceptDialog
var sheet_text:TextEdit
var workbench:VBoxContainer
var log_button:Button
var part_view:=preload("res://part_view.gd").new()
var logbook:=preload("res://logbook.gd").new()
var review_button:Button
var workshop_button:Button
var evaluated:Dictionary
var omitted:=0
var omissions:=""
var cell := Cell.new()
var viewport := SubViewport.new()
var viewport_box := SubViewportContainer.new()
var tool_select := OptionButton.new()
var tool_name:Label
var info:Label
var source:Label
var state:Label
var comparison:Label
var tip:Label
var status:Label
var elapsed:Label
var play:Button
var next_tool:Button
var slider := HSlider.new()
var buttons := []
var modes := []
var fields := {}
var inspector:VBoxContainer
var file := FileDialog.new()
var dialog := AcceptDialog.new()
var tools := []
var job := {}
var selected := 0
var nominal := false
var time := 1.0
var running := false
var dragging := false
var click_start:=Vector2.ZERO
var pocket_click:=false
var invalid := false
var example := true

func skin(bg:Color, radius:=6, horizontal:=12, vertical:=8) -> StyleBoxFlat:
	var s := StyleBoxFlat.new()
	s.bg_color=bg
	s.set_corner_radius_all(radius)
	s.content_margin_left=horizontal
	s.content_margin_right=horizontal
	s.content_margin_top=vertical
	s.content_margin_bottom=vertical
	return s

func frame(parent:Control,bg:Color,wide:int=12,high:int=10) -> PanelContainer:
	var f := PanelContainer.new()
	parent.add_child(f)
	f.add_theme_stylebox_override("panel",skin(bg,0,wide,high))
	return f

func row(parent:Control,gap:=8) -> HBoxContainer:
	var r:=HBoxContainer.new()
	parent.add_child(r)
	r.add_theme_constant_override("separation",gap)
	return r

func column(parent:Control,gap:=8) -> VBoxContainer:
	var c:=VBoxContainer.new()
	parent.add_child(c)
	c.add_theme_constant_override("separation",gap)
	return c

func text(parent:Control,content:String,size_pt:=16,col:=INK,wrap:=false) -> Label:
	var l:=Label.new()
	parent.add_child(l)
	l.text=content
	if size_pt>=18:
		var heading:=FontVariation.new()
		heading.base_font=theme.default_font
		heading.variation_embolden=0.5
		l.add_theme_font_override("font",heading)
	l.add_theme_font_size_override("font_size",size_pt)
	l.add_theme_color_override("font_color",col)
	if wrap:
		l.autowrap_mode=TextServer.AUTOWRAP_WORD_SMART
	return l

func gap(parent:Control):
	var space:=Control.new()
	parent.add_child(space)
	space.size_flags_horizontal=Control.SIZE_EXPAND_FILL

func focus_ring() -> StyleBoxFlat:
	var border:=skin(Color.TRANSPARENT,7,0,0)
	border.set_border_width_all(2)
	border.border_color=Color("4485c8")
	return border

func paint(b:Button,chosen:bool):
	var strong:=chosen and b not in buttons and b not in modes
	var fg:=PANEL if strong else (INK if chosen else DIM)
	b.add_theme_stylebox_override("normal",skin(INK if strong else (RAISED if chosen else PANEL),7,10,7))
	b.add_theme_stylebox_override("hover",skin(Color("404147") if strong else DEEP,7,10,7))
	b.add_theme_stylebox_override("pressed",skin(DIM if strong else LINE,7,10,7))
	b.add_theme_stylebox_override("focus",focus_ring())
	b.add_theme_color_override("font_color",fg)
	b.add_theme_color_override("font_focus_color",fg)
	b.add_theme_color_override("font_hover_color",PANEL if strong else INK)
	b.add_theme_color_override("font_pressed_color",PANEL if strong else INK)
	b.add_theme_font_size_override("font_size",15)
	b.add_theme_color_override("icon_normal_color",fg)
	b.add_theme_color_override("icon_hover_color",PANEL if strong else INK)
	b.add_theme_color_override("icon_pressed_color",PANEL if strong else INK)
	b.add_theme_color_override("icon_focus_color",fg)
	b.add_theme_color_override("icon_disabled_color",Color("a9aeb1"))
	b.add_theme_stylebox_override("disabled",skin(DEEP,7,10,7))
	b.add_theme_color_override("font_disabled_color",Color("878c8e"))
	b.add_theme_constant_override("h_separation",7)

func segment(b:Button,active:bool):
	paint(b,false)
	var style:=skin(PANEL if active else RAISED,6,9,6)
	if active:
		style.shadow_size=2
		style.shadow_offset=Vector2(0,1)
		style.shadow_color=Color(0,0,0,0.09)
	b.add_theme_stylebox_override("normal",style)
	b.add_theme_color_override("font_color",INK if active else DIM)

func action(parent:Control,title:String,callback:Callable,primary:=false) -> Button:
	var b:=Button.new()
	parent.add_child(b)
	b.text=title
	b.mouse_default_cursor_shape=Control.CURSOR_POINTING_HAND
	b.pressed.connect(callback)
	paint(b,primary)
	return b

func home_button(parent:Control) -> Button:
	var b:=action(parent,"",func():
		if workbench.visible:
			part_view.enter()
		part_view.home.start())
	b.tooltip_text="QCAM Home    "+("⌘ ⇧ H" if OS.get_name()=="macOS" else "Ctrl Shift H")
	b.accessibility_name="QCAM Home"
	b.custom_minimum_size=Vector2(44,38)
	b.icon=preload("res://cutter.svg")
	b.texture_filter=CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	b.icon_alignment=HORIZONTAL_ALIGNMENT_CENTER
	b.expand_icon=true
	for state in ["normal","hover","pressed","disabled","focus"]:
		b.add_theme_color_override("icon_"+state+"_color",Color.WHITE)
		if state!="focus":
			var bg:=LINE if state=="pressed" else (Color("e4e4e7") if state=="hover" else Color.TRANSPARENT)
			b.add_theme_stylebox_override(state,skin(bg,8,6,5))
	return b

func editor(parent:Control) -> LineEdit:
	var edit:=LineEdit.new()
	parent.add_child(edit)
	edit.add_theme_stylebox_override("normal",skin(DEEP,7,10,7))
	edit.add_theme_stylebox_override("focus",focus_ring())
	edit.add_theme_stylebox_override("read_only",skin(RAISED,7,10,7))
	edit.add_theme_color_override("font_uneditable_color",DIM)
	edit.add_theme_color_override("font_color",INK)
	edit.add_theme_color_override("caret_color",INK)
	edit.add_theme_color_override("font_placeholder_color",DIM)
	edit.add_theme_color_override("selection_color",Color("bfd8f1"))
	edit.add_theme_color_override("font_selected_color",INK)
	edit.add_theme_font_size_override("font_size",15)
	return edit

func field(title:String,key:String):
	var r:=row(inspector)
	text(r,title,15)
	gap(r)
	var edit:=editor(r)
	edit.placeholder_text="Required"
	edit.alignment=HORIZONTAL_ALIGNMENT_RIGHT
	edit.custom_minimum_size.x=108
	edit.max_length=10
	edit.text_changed.connect(func(_s): read_values())
	edit.text_submitted.connect(func(_s): edit.release_focus())
	fields[key]=edit

func rule():
	var l:=ColorRect.new()
	inspector.add_child(l)
	l.color=LINE
	l.custom_minimum_size.y=1

func _ready():
	get_window().min_size=Vector2i(1024,680)
	get_window().title="QCAM"
	if DisplayServer.screen_get_scale()>1:
		var rect:=DisplayServer.screen_get_usable_rect()
		var width:=mini(2480,mini(int(rect.size.x*0.89),int(rect.size.y*1.4)))
		if width>1440:
			get_window().size=Vector2i(width,roundi(width*0.625))
			get_window().position=rect.position+(rect.size-get_window().size)/2
	var font:=SystemFont.new()
	font.font_names=PackedStringArray(["SF Pro Text","Segoe UI","Helvetica Neue","Arial"])
	theme=Theme.new()
	theme.default_font=font
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var root:=column(self,1)
	workbench=root
	root.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var bar:=row(frame(root,PANEL,22,12),12)
	home_button(bar)
	text(bar,"QCAM",21)
	bar.add_child(VSeparator.new())
	for i in range(2):
		part_buttons.append(action(bar,["Camera fixture","OpenPocket"][i],switch_part.bind(i==1)))
	bar.add_child(VSeparator.new())
	action(bar,"STEP inspection",part_view.enter)
	shop_title=text(bar,"Demo",15,DIM)
	shop_title.clip_text=true
	shop_title.size_flags_horizontal=SIZE_EXPAND_FILL
	action(bar,"About",about)
	workshop_button=action(bar,"Workshop",open_setup)
	review_button=action(bar,"Review sheet",show_review)
	log_button=action(bar,"Review log",logbook.open_log,true)
	var center:=row(root,1)
	center.size_flags_vertical=SIZE_EXPAND_FILL
	var left:=column(center,1)
	left.size_flags_horizontal=SIZE_EXPAND_FILL
	var toolbar:=row(frame(left,PANEL,14,8),4)
	for i in range(3):
		var button:=action(toolbar,["Vise","Workcell","Section"][i],change_mode.bind(i))
		button.tooltip_text="Shortcut  %d"%(i+1)
		buttons.append(button)
	gap(toolbar)
	for i in range(2):
		modes.append(action(toolbar,["Planned","Measured"][i],choose_basis.bind(i==0)))
	action(toolbar,"Fit view",reset_view).tooltip_text="Shortcut  F"
	viewport_box.stretch=true
	viewport_box.size_flags_vertical=SIZE_EXPAND_FILL
	viewport_box.mouse_filter=MOUSE_FILTER_STOP
	viewport_box.gui_input.connect(navigate)
	left.add_child(viewport_box)
	viewport.own_world_3d=true
	viewport.msaa_3d=Viewport.MSAA_4X
	viewport_box.add_child(viewport)
	viewport.add_child(cell)
	drawing.attach(viewport_box,cell)
	viewport.size_changed.connect(cell.update_camera)
	var controls:=column(frame(left,PANEL,20,13),10)
	var timeline:=row(controls,15)
	plate_only.append(timeline)
	play=action(timeline,"Replay",toggle_play)
	play.add_theme_stylebox_override("normal",skin(RAISED,8))
	play.custom_minimum_size.x=100
	status=text(timeline,"Inspect",15)
	status.custom_minimum_size.x=166
	timeline.add_child(slider)
	slider.size_flags_horizontal=SIZE_EXPAND_FILL
	slider.add_theme_stylebox_override("slider",skin(LINE,2,1,2))
	for key in ["grabber_area","grabber_area_highlight"]:
		slider.add_theme_stylebox_override(key,skin(INK,2,1,2))
	slider.add_theme_color_override("icon_modulate",INK)
	slider.max_value=1
	slider.step=0.001
	slider.value=1
	slider.value_changed.connect(scrub)
	elapsed=text(timeline,"100%",15,DIM)
	elapsed.custom_minimum_size.x=54
	hints=text(controls,"Drag to orbit     •     Shift + drag to pan     •     Scroll to zoom     •     Space to play or pause",14,DIM)
	var sidebar:=frame(center,PANEL,18,16)
	sidebar.custom_minimum_size.x=366
	var scroll:=ScrollContainer.new()
	scroll.horizontal_scroll_mode=ScrollContainer.SCROLL_MODE_DISABLED
	sidebar.add_child(scroll)
	scroll.follow_focus=true
	scroll.add_child(setup)
	setup.build(self)
	inspector=column(scroll,9)
	inspector.size_flags_horizontal=SIZE_EXPAND_FILL
	var title:=row(inspector)
	text(title,"Tool assembly",19)
	gap(title)
	action(title,"Open library…",open_file).tooltip_text="Use another Fusion library for this session"
	decision=text(inspector,"",14,DIM,true)
	paint(tool_select,false)
	tool_select.add_theme_stylebox_override("normal",skin(DEEP,7))
	tool_select.add_theme_color_override("font_color",INK)
	tool_select.add_theme_constant_override("modulate_arrow",1)
	tool_select.add_theme_constant_override("arrow_margin",10)
	inspector.add_child(tool_select)
	tool_select.fit_to_longest_item=false
	tool_select.custom_minimum_size.y=38
	tool_select.item_selected.connect(select_tool)
	tool_name=text(inspector,"",17,INK,true)
	info=text(inspector,"",14,DIM,true)
	confirm_geometry=action(inspector,"Verify tool geometry",toggle_geometry)
	confirm_geometry.add_theme_stylebox_override("normal",skin(RAISED,8))
	var plate_first:=inspector.get_child_count()
	field("Measured stickout","stick")
	field("Holder diameter","holder")
	rule()
	text(inspector,"Fixture",19)
	summary=text(inspector,"",14,DIM,true)
	field("Pocket depth","depth")
	field("Planned jaw rise","plan_jaw")
	field("Actual jaw rise","jaw")
	field("Required gap","margin")
	for index in range(plate_first,inspector.get_child_count()):
		plate_only.append(inspector.get_child(index))
	case_only=column(inspector,10)
	text(case_only,"Magnet pockets",19)
	text(case_only,Enclosure.SUMMARY,15,DIM,true)
	var positions:=row(case_only)
	for i in range(4):
		var b:=action(positions,"P%d"%(i+1),focus_pocket.bind(i))
		b.size_flags_horizontal=SIZE_EXPAND_FILL
		pocket_buttons.append(b)
	case_coordinates=text(case_only,"",14,INK,true)
	case_legend=text(case_only,"",14,DIM,true)
	text(case_only,"OpenPocket by TanskiSzymon   ·   CERN-OHL-P 2.0\nPublished design   ·   No physical validation",13,DIM,true)
	rule()
	state=text(inspector,"",22,ALERT,true)
	comparison=text(inspector,"",16,INK,true)
	tip=text(inspector,"",15,DIM,true)
	next_tool=action(inspector,"Compare",select_next,true)
	source=text(inspector,"",14,DIM,true)
	var bottom:=row(frame(root,DEEP,20,8))
	footer=text(bottom,"Single-position study   ·   Illustrative motion only   ·   No machine output",14,DIM)
	gap(bottom)
	text(bottom,"Units   mm",13,DIM)
	add_child(file)
	file.access=FileDialog.ACCESS_FILESYSTEM
	file.file_mode=FileDialog.FILE_MODE_OPEN_FILE
	file.use_native_dialog=true
	file.filters=PackedStringArray(["*.json ; Fusion tool library"])
	file.file_selected.connect(func(path):
		if setup.visible:
			setup.load_library(path)
		else:
			import_tools(path)
	)
	add_child(dialog)
	dialog.dialog_autowrap=true
	dialog.min_size=Vector2i(630,350)
	build_sheet()
	add_child(logbook)
	logbook.build(self)
	add_child(part_view)
	part_view.build(self)
	reset_example()
	open_setup(true)
	part_view.enter()

func open_setup(first:=false):
	running=false
	update_play()
	setup.visible=true
	inspector.visible=false
	setup.resume.visible=not first
	setup.show_page(0)
	workshop_button.hide()
	review_button.hide()
	if first:
		change_mode(1)

func close_setup():
	setup.hide()
	inspector.show()
	inspector.get_parent().scroll_vertical=0
	workshop_button.show()
	review_button.show()

func apply_workshop(profile:Dictionary):
	machine=profile.machine
	example=false
	omitted=profile.count-profile.tools.size()
	omissions=""
	tools=profile.tools
	job={"depth":18.0,"plan_jaw":machine.plan_jaw,"jaw":null,"margin":machine.margin}
	shop_title.text=machine.mill
	source.text="%d tools   ·   %d omitted   ·   Local workshop"%[tools.size(),omitted]
	reset_tools()

func about():
	if case_mode:
		dialog.title="OpenPocket    CAD review"
		dialog.dialog_text="The shell is an open hardware design by TanskiSzymon. The author describes it as unbuilt. QCAM contributors converted the mesh to GLB and adjusted the finish on 2026-12-22. See examples/openpocket for the original mesh and CERN-OHL-P-2.0 license.\n\nOnly the nominal cutter size, flute coverage and projection relative to the top rim are screened. The 3D rings illustrate diameter. There is no verified machining path, measured assembly or fixture for this part."
		dialog.popup_centered(Vector2i(630,360))
		return
	dialog.title="QCAM    Desktop study"
	dialog.dialog_text="This example tests reach at a single position in an existing pocket. Red marks predicted holder interference. The playback is illustrative, not a verified machine path.\n\nStickout is the distance between the tool tip and holder nose. Measure the largest holder diameter. Jaw rise is relative to the plate top. The nearest jaw is 7 mm from the pocket wall. Use the shop's required gap.\n\nQCAM contributors • MIT license\nGodot Engine • godotengine.org/license"
	dialog.popup_centered(Vector2i(630,360))

func open_file():
	running=false
	update_play()
	file.popup_centered_ratio(0.7)

func show_error(message:String):
	dialog.title="Library not loaded"
	dialog.dialog_text=message+"\n\nThe previous library is still displayed."
	dialog.popup_centered(Vector2i(630,350))

func import_tools(path:String):
	var doc=Shop.read_json(path)
	var skips:={}
	var parsed:=Tools.parse_library(doc,skips)
	if parsed.is_empty():
		show_error("No supported straight flat end mills.\n"+(Tools.skip_summary(skips) if not skips.is_empty() else "Choose a valid tool library (.json) up to 16 MiB and 5,000 rows."))
		return
	omissions=Tools.skip_summary(skips)
	tools=parsed
	omitted=doc.data.size()-tools.size()
	if example:
		machine={}
		shop_title.text="Session only"
		job={"depth":18.0,"plan_jaw":null,"jaw":null,"margin":null}
	example=false
	source.text="%d of %d imported   ·   %d skipped on import"%[tools.size(),doc.data.size(),omitted]
	reset_tools(case_mode)

func reset_example(index:=0):
	example=true
	machine={}
	omitted=0
	omissions=""
	shop_title.text="Shop A   ·   Example" if index==0 else "Shop B   ·   Example"
	tools=Tools.EXAMPLE.duplicate(true)
	if index==1:
		tools.remove_at(1)
	job={"depth":18.0,"plan_jaw":10.0,"jaw":10.0,"margin":2.0}
	source.text="Simulated measurements   ·   Example only"
	reset_tools()

func reset_tools(keep_case:=false):
	close_setup()
	set_part(keep_case)
	summary.text="100 × 60 × 26 plate   ·   42 × 24 pocket, R6"
	fields.margin.editable=machine.is_empty()
	fields.plan_jaw.editable=machine.is_empty()
	if not machine.is_empty():
		summary.text+="\n"+machine.vise+"   ·   "+machine.interface
	nominal=false
	tool_select.clear()
	for t in tools:
		tool_select.add_item(t.name)
	for key in job:
		fields[key].text=str(job[key]) if job[key]!=null else ""
	cell.set_mode(3 if case_mode else 0)
	select_tool(0)

func select_tool(i:int):
	selected=i
	tool_select.select(i)
	var t:Dictionary=tools[i]
	tool_name.text=t.part
	info.text="Ø%s    ·    Flute %s    ·    Planned stickout %s"%[t.d,t.flute,t.plan]
	for key in ["stick","holder"]:
		fields[key].text=str(t[key]) if t[key]>0 else ""
	read_values()

func alternative() -> int:
	return evaluated.best if evaluated.best!=selected else -1

func select_next():
	var i:=alternative()
	select_tool(i if i>=0 else (selected+1)%tools.size())

func read_values():
	invalid=false
	var limits={"depth":[0.01,25.99],"plan_jaw":[-20,30],"jaw":[-20,30],"holder":[0.01,150],"stick":[0.01,180],"margin":[0.001,7]}
	for key in fields:
		var e:LineEdit=fields[key]
		var content:=e.text.strip_edges()
		var v:=content.to_float()
		var ok:bool=content.is_valid_float() and is_finite(v) and v>=limits[key][0] and v<=limits[key][1]
		e.add_theme_color_override("font_color",INK if ok else ALERT)
		e.tooltip_text="Range %s to %s mm"%limits[key] if e.editable else "Saved workshop setting"
		if not ok:
			invalid=true
		if key in job:
			job[key]=v if ok else null
		else:
			tools[selected][key]=v if ok else 0.0
	refresh()

func choose_basis(plan:bool):
	nominal=plan
	refresh()

func refresh():
	running=false
	time=1
	var t:Dictionary=tools[selected]
	confirm_geometry.visible=t.get("unverified",false)
	confirm_geometry.text="Undo geometry confirmation" if t.get("confirmed",false) else "I verified a square tip and zero taper"
	evaluated=Enclosure.inspect(tools) if case_mode else Tools.shortlist(tools,job,machine)
	var result:Dictionary=evaluated.results[selected]
	if case_mode:
		decision.text="Nominal fit  %d    ·    Review  %d    ·    Size mismatch  %d"%[evaluated.candidates,evaluated.unresolved,tools.size()-evaluated.candidates-evaluated.unresolved]
	elif evaluated.best>=0:
		decision.text="Best gap   ·   %s   ·   %s mm"%[tools[evaluated.best].name,evaluated.gap]
	elif evaluated.unresolved>0:
		decision.text="No confirmed match   ·   %d need review"%evaluated.unresolved
	else:
		decision.text="No matching assembly in this library"
	decision.add_theme_color_override("font_color",GREEN if evaluated.best>=0 else GOLD)
	var colors={"nominal":INK,"candidate":GREEN,"hold":ALERT,"changed":GOLD,"missing":GOLD,"exclude":ALERT}
	var names={"nominal":"Nominal fit","candidate":"Candidate","hold":"Hold for review","changed":"Setup changed","missing":"Check inputs","exclude":"Excluded"}
	for index in range(tools.size()):
		var label:String=tools[index].name+"     ·     "+names[evaluated.results[index].state]
		if tool_select.get_item_text(index)!=label:
			tool_select.set_item_text(index,label)
	state.text=names[result.state]
	state.add_theme_color_override("font_color",colors[result.state])
	tip.text=result.issue
	if result.has("measured"):
		comparison.text="Jaw gap     %+.3f  →  %+.3f mm"%[result.planned,result.measured]
	else:
		comparison.text="No comparison available"
	next_tool.visible=tools.size()>1
	var i:=alternative()
	next_tool.text="Compare   "+tools[i].name if i>=0 else "Next tool"
	if case_mode:
		cell.enclosure.mark(t)
		drawing.cutter_diameter=t.d
		if t.d>40:
			case_legend.text="Green marks the pocket. Cutter outline hidden above Ø40 mm."
		elif t.d>=Enclosure.DIAMETER:
			case_legend.text="Green marks the pocket. The red cutter outline meets or exceeds its edge."
		else:
			case_legend.text="Green marks the pocket. Gold shows the cutter diameter at center."
		comparison.text="Diameter difference   %+.3f mm"%(Enclosure.DIAMETER-t.d)
		drawing.queue_redraw()
		update_buttons()
		return
	var j:=job.duplicate()
	if j.depth==null:
		j.depth=18.0
	var visible_tool:=t.duplicate()
	if not result.has("measured"):
		visible_tool.holder=0
	cell.configure(visible_tool,j,nominal)
	drawing.result=result
	play.disabled=not cell.preview
	slider.editable=cell.preview
	update_play()
	update_buttons()

func update_buttons():
	for i in range(3):
		paint(buttons[i],cell.mode%3==i)
	if case_mode:
		hints.text="Click a pocket to inspect     •     Shift + drag to pan     •     Scroll to zoom" if cell.mode==4 else "Drag to orbit     •     Shift + drag to pan     •     Scroll to zoom     •     Press 2 to select a pocket"
	paint(modes[0],nominal)
	paint(modes[1],not nominal)

func change_mode(mode:int):
	cell.set_mode(mode+3 if case_mode else mode)
	refresh()

func reset_view():
	cell.set_mode(cell.mode)
	drawing.queue_redraw()
	update_buttons()

func toggle_play():
	if case_mode or not cell.preview:
		return
	if time>=1:
		if cell.mode!=1:
			change_mode(1)
		time=0
	running=not running
	update_play()

func scrub(value:float):
	if case_mode or not cell.preview:
		return
	running=false
	time=value
	update_play()

func update_play():
	if tools.is_empty() or case_mode: return
	cell.pose(time)
	drawing.at_endpoint=time>=1
	drawing.queue_redraw()
	slider.set_value_no_signal(time)
	play.text="Pause" if running else ("Replay" if time>=1 else "Play")
	elapsed.text="%d%%"%roundi(time*100)
	status.text="Loading plate" if time<0.4 else ("Retracting arm" if time<0.8 else ("Checking reach" if time<1 else "Inspect endpoint"))
	if not cell.preview:
		status.text="Tool hidden"

func _process(delta:float):
	if running:
		time=minf(1,time+delta/6)
		if time>=1: running=false
		update_play()

func zoom(factor:float):
	cell.distance=clampf(cell.distance*factor,38,1000)
	cell.update_camera()

func pan(offset:Vector2):
	var basis:=cell.camera.global_basis
	cell.focus+=(basis.y*offset.y-basis.x*offset.x)*cell.distance*0.001
	cell.update_camera()

# Ray through the actual rendered pixel to the known plane of the pocket rims.
# Only the fixed top view is pickable, so walls cannot obscure a selection.
func pocket_at(pixel:Vector2) -> int:
	if not case_mode or cell.mode!=4 or not viewport_box.size.x or not viewport_box.size.y:
		return -1
	var at:=pixel*viewport.get_visible_rect().size/viewport_box.size
	var origin:Vector3=cell.camera.project_ray_origin(at)
	var dir:Vector3=cell.camera.project_ray_normal(at)
	var hit=Plane(Vector3.UP,0).intersects_ray(origin,dir)
	if hit!=null:
		for i in range(Enclosure.CENTERS.size()):
			if Enclosure.CENTERS[i].distance_to(hit)<=Enclosure.DIAMETER/2:
				return i
	return -1

func navigate(event:InputEvent):
	drawing.queue_redraw()
	if event is InputEventMouseButton:
		if event.button_index==MOUSE_BUTTON_LEFT or event.button_index==MOUSE_BUTTON_MIDDLE:
			dragging=event.pressed
			if event.pressed:
				click_start=event.position
				pocket_click=event.button_index==MOUSE_BUTTON_LEFT and not event.shift_pressed
			elif pocket_click and event.button_index==MOUSE_BUTTON_LEFT and event.position.distance_to(click_start)<5:
				pocket_click=false
				var index:=pocket_at(event.position)
				if index>=0:
					focus_pocket(index)
		if not event.pressed:
			return
		if get_viewport().gui_get_focus_owner():
			get_viewport().gui_get_focus_owner().release_focus()
		if event.button_index==MOUSE_BUTTON_WHEEL_UP: zoom(0.88)
		if event.button_index==MOUSE_BUTTON_WHEEL_DOWN: zoom(1.14)
	elif event is InputEventMouseMotion and dragging:
		if event.position.distance_to(click_start)>=5:
			pocket_click=false
		if event.button_mask&MOUSE_BUTTON_MASK_MIDDLE or (event.button_mask&MOUSE_BUTTON_MASK_LEFT and event.shift_pressed):
			pan(event.relative)
		elif event.button_mask&MOUSE_BUTTON_MASK_LEFT and cell.mode not in [2,4]:
			cell.yaw-=event.relative.x*0.006
			cell.pitch=clampf(cell.pitch+event.relative.y*0.006,-0.12,1.5)
			cell.update_camera()
	elif event is InputEventMagnifyGesture:
		zoom(1.0/maxf(0.1,event.factor))
	elif event is InputEventPanGesture:
		pan(event.delta*-4)

func _unhandled_key_input(event:InputEvent):
	if event is InputEventKey and event.pressed and not event.echo and (part_view.visible or part_view.home.visible):
		var home=part_view.home
		if event.is_command_or_control_pressed() and not home.busy and part_view.reader.pid<=0:
			if event.keycode==KEY_N and not home.plate.is_visible_in_tree():
				home.new_part()
				return
			if event.keycode==KEY_O and not home.plate.is_visible_in_tree():
				part_view.choose()
				return
			if event.keycode==KEY_H and event.shift_pressed and not home.visible:
				home.start()
				return
		if home.visible:
			home.shortcut(event)
			return
	if part_view.visible:
		part_view.shortcut(event)
		return
	if logbook.visible:
		if event is InputEventKey and event.is_pressed() and event.keycode==KEY_ESCAPE:
			logbook.close_log()
		return
	if event is InputEventKey and event.pressed and not event.echo and not get_viewport().gui_get_focus_owner() is LineEdit:
		match event.keycode:
			KEY_1: change_mode(0)
			KEY_2: change_mode(1)
			KEY_3: change_mode(2)
			KEY_F: reset_view()
			KEY_SPACE: toggle_play()

func build_sheet():
	sheet=AcceptDialog.new()
	add_child(sheet)
	sheet.title="Tool review"
	sheet_text=TextEdit.new()
	sheet_text.editable=false
	sheet.add_theme_stylebox_override("panel",skin(PANEL,8,16,12))
	sheet_text.add_theme_stylebox_override("read_only",skin(DEEP,8,17,14))
	sheet_text.add_theme_stylebox_override("focus",focus_ring())
	sheet_text.add_theme_color_override("font_readonly_color",INK)
	sheet_text.add_theme_color_override("font_color",INK)
	sheet_text.add_theme_color_override("selection_color",Color("c7deef"))
	sheet_text.add_theme_color_override("font_selected_color",INK)
	sheet_text.add_theme_constant_override("line_spacing",5)
	sheet.get_ok_button().text="Close"
	paint(sheet.get_ok_button(),false)
	sheet.get_ok_button().add_theme_stylebox_override("normal",skin(RAISED,8))
	sheet_text.wrap_mode=TextEdit.LINE_WRAPPING_BOUNDARY
	sheet_text.custom_minimum_size=Vector2(720,440)
	sheet.add_child(sheet_text)
	paint(sheet.add_button("Copy review",true,"copy"),true)
	sheet.custom_action.connect(func(action_name):
		if action_name=="copy":
			DisplayServer.clipboard_set(sheet_text.text)
	)

func value_mm(v) -> String:
	return "unknown" if v==null or v==0.0 else str(v)+" mm"

func review_text() -> String:
	if case_mode:
		return case_review()
	var lines:=PackedStringArray(["QCAM    Camera test fixture    Rev B",shop_title.text,source.text])
	if not machine.is_empty():
		lines.append("%s   ·   %s   ·   Travel XYZ %s × %s × %s mm"%[machine.interface,machine.vise,machine.x,machine.y,machine.z])
	lines.append("Plate 100 × 60 × 26 mm   ·   Pocket 42 × 24 mm R6   ·   Wall 7 mm")
	lines.append("Depth %s   ·   Required gap %s"%[value_mm(job.depth),value_mm(job.margin)])
	lines.append("Jaw rise, planned    actual (mm)   %s    %s"%[job.plan_jaw if job.plan_jaw!=null else "unknown",job.jaw if job.jaw!=null else "unknown"])
	lines.append("")
	lines.append(decision.text)
	lines.append("Ranking uses the smaller of jaw and plate clearance. Ties keep library order.")
	for i in range(tools.size()):
		var t:Dictionary=tools[i]
		var result:Dictionary=evaluated.results[i]
		lines.append("")
		lines.append("%s   ·   %s   ·   %s"%[t.name,t.part,result.state.to_upper()])
		lines.append("Edge %s   ·   Overall %s   ·   Holder Ø %s"%[value_mm(t.flute),value_mm(t.overall),value_mm(t.holder)])
		lines.append("Stickout   %s planned    %s measured"%[value_mm(t.plan),value_mm(t.stick)])
		if result.has("measured"):
			lines.append("Jaw gap   %+.3f mm planned    %+.3f mm measured"%[result.planned,result.measured])
		lines.append(evidence(t,result))
	lines.append("")
	lines.append("One position only. No motion, spindle compatibility, cutting conditions or safety verification. Review the full setup and toolpaths separately.")
	return "\n".join(lines)

func show_review():
	running=false
	update_play()
	sheet_text.text=review_text()
	if not omissions.is_empty():
		sheet_text.text+="\n\nOmitted source rows\n"+omissions
	sheet_text.scroll_vertical=0
	sheet.popup_centered_clamped(Vector2i(845,560),0.9)

func switch_part(show_case:bool):
	if setup.visible:
		close_setup()
	set_part(show_case)
	change_mode(0)

func set_part(show_case:bool):
	case_mode=show_case
	running=false
	nominal=false
	case_only.visible=case_mode
	for ctl in plate_only+modes:
		ctl.visible=not case_mode
	for i in range(2):
		paint(part_buttons[i],case_mode==(i==1))
	for i in range(3):
		buttons[i].text=["Enclosure","Top","Detail"][i] if case_mode else ["Vise","Workcell","Section"][i]
	if case_mode:
		footer.text="Nominal dimensions only   ·   No fixture or path check   ·   No machine output"
		focus_pocket(0,false)
	else:
		footer.text="Single-position study   ·   Illustrative motion only   ·   No machine output"
		hints.text="Drag to orbit     •     Shift + drag to pan     •     Scroll to zoom     •     Space to play or pause"

func focus_pocket(index:int,detail:=true):
	cell.enclosure.focus_index=index
	var p:Vector3=Enclosure.CENTERS[index]
	case_coordinates.text="P%d     X %+.1f     Y %+.1f     Z −2.1 mm"%[index+1,p.x,-p.z]
	for i in range(4):
		var b:Button=pocket_buttons[i]
		paint(b,false)
		b.add_theme_stylebox_override("normal",skin(RAISED if i==index else PANEL))
	if detail:
		change_mode(2)

func toggle_geometry():
	var t:Dictionary=tools[selected]
	if t.get("unverified",false):
		t.confirmed=not t.confirmed
		refresh()

func evidence(t:Dictionary,result:Dictionary) -> String:
	var note:String=result.issue
	if t.get("unverified",false):
		note+=" Tip and taper confirmed by user." if t.confirmed else " Tip or taper absent in file."
	return note

func case_review() -> String:
	var lines:=PackedStringArray(["QCAM    OpenPocket    Magnet pockets",shop_title.text,source.text,Enclosure.SUMMARY,
		"Nominal design only. The author reports no build. No verified fixture, holder clearance or path.",
		"Diameter must be below 10.3 mm. Require 2.1 mm cutting edge and planned stickout above 11.7 mm for this screen.",
		decision.text])
	for i in range(tools.size()):
		var t:Dictionary=tools[i]
		var result:Dictionary=evaluated.results[i]
		lines.append("")
		lines.append("%s   ·   %s   ·   %s"%[t.name,t.part,result.state.to_upper()])
		lines.append("Flute %s   ·   Planned stickout %s"%[value_mm(t.flute),value_mm(t.plan)])
		lines.append(evidence(t,result))
	return "\n".join(lines)
