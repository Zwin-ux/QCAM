extends Node
## Non-modal selection on the viewport. The inspector owns detailed actions.
const Icons=preload("res://geometry/glyphs.gd")
const PAPER:=Color("f3f3f5")
var view
var app
var scene
var panel:PanelContainer
var sidebar:Button
var demo_button:Button
var dock:PanelContainer
var dock_bar:HBoxContainer
var modes:=[]
var options:=MenuButton.new()
var agent:=preload("res://geometry/agent_session.gd").new()
var views:=MenuButton.new()
var file_menu:=MenuButton.new()
var card:=PanelContainer.new()
var heading:Label
var home:Button
var mark:TextureRect
var facts:=[]
var warning:Label
var action:Button
var key_hint:Label
var leader:=Control.new()
var location:=Vector2.ZERO
var dismissed:=false
var detailed:=false
var footer:PanelContainer
var busy:=false
var last_color:=Color.WHITE

func shell(radius:int,padding:int) -> StyleBoxFlat:
	var box:StyleBoxFlat=app.skin(Color("fbfbfc"),radius,padding,padding)
	box.border_color=Color(0.12,0.12,0.14,0.13)
	box.set_border_width_all(1)
	box.shadow_size=12
	box.shadow_offset=Vector2(0,4)
	box.shadow_color=Color(0.04,0.05,0.07,0.10)
	return box

func button(parent:Control,name_key:String,caption:String,callback:Callable,control:Button=null) -> Button:
	var b:=control if control else Button.new()
	parent.add_child(b)
	if callback.is_valid():
		b.pressed.connect(callback)
	b.icon=Icons.get_icon(name_key,26)
	b.tooltip_text=caption
	b.accessibility_name=caption
	b.focus_mode=Control.FOCUS_ALL
	b.icon_alignment=HORIZONTAL_ALIGNMENT_CENTER
	b.custom_minimum_size=Vector2(44,36)
	b.mouse_default_cursor_shape=Control.CURSOR_POINTING_HAND
	app.paint(b,false)
	for state in ["normal","disabled","hover","pressed","hover_pressed"]:
		var bg:=Color.TRANSPARENT if state in ["normal","disabled"] else Color("e4e4e7")
		b.add_theme_stylebox_override(state,app.skin(bg,8,4,4))
	b.add_theme_color_override("icon_normal_color",app.INK)
	return b

func build(owner,workspace:Control,details:PanelContainer,bar:PanelContainer):
	view=owner
	app=view.app
	scene=view.scene
	panel=details
	var surface:=shell(18,18)
	surface.bg_color=app.PANEL
	surface.shadow_size=8
	panel.add_theme_stylebox_override("panel",surface)
	footer=bar
	var header:=Control.new()
	view.header_panel.add_child(header)
	header.custom_minimum_size.y=54
	header.gui_input.connect(drag_window)
	var mac:=OS.get_name()=="macOS" and DisplayServer.get_name()!="headless"
	home=app.home_button(header)
	home.position=Vector2(107 if mac else 14,8)
	home.size=home.custom_minimum_size
	view.controls.append(home)
	var divider:=ColorRect.new()
	header.add_child(divider)
	divider.position=home.position+Vector2(52,7)
	divider.size=Vector2(1,24)
	divider.color=Color("c8c9cd")
	divider.mouse_filter=Control.MOUSE_FILTER_IGNORE
	sidebar=button(header,"work","Project   ·   ⌘ B or Ctrl B",view.suite.toggle)
	sidebar.text="Project"
	sidebar.icon_alignment=HORIZONTAL_ALIGNMENT_LEFT
	sidebar.add_theme_color_override("font_color",app.INK)
	sidebar.custom_minimum_size.x=108
	sidebar.position=home.position+Vector2(67,1)
	sidebar.size=sidebar.custom_minimum_size
	add_child(agent)
	agent.build(view,header,sidebar.position.x+116)
	agent.stop_button.get_parent().visibility_changed.connect(sync,CONNECT_DEFERRED)
	var group:HBoxContainer=app.row(header,16)
	group.set_anchors_and_offsets_preset(Control.PRESET_CENTER_RIGHT)
	group.grow_horizontal=Control.GROW_DIRECTION_BEGIN
	group.grow_vertical=Control.GROW_DIRECTION_BOTH
	group.offset_right=-18
	var open:=button(group,"folder","Open file…",view.choose)
	button(group,"ruler","Drawing and measurements   G",func(): view.suite.review.enter(true))
	button(group,"more","More actions",Callable(),options)
	var menu:=options.get_popup()
	menu.prefer_native_menu=true
	for name in ["Compare tools    C","Plan slot    P","Zoom to selection    D","Show edges","Workshop","Connect agent…"]:
		menu.add_item(name,menu.item_count)
	options.about_to_popup.connect(update_menu)
	menu.id_pressed.connect(context_action)
	view.controls.append_array([options,open])
	title_menu(header)
	build_dock(workspace)
	build_card(workspace)
	scene.camera_changed.connect(place)
	scene.missed.connect(dismiss)
	view.reference.visibility_changed.connect(sync_window)
	view.visibility_changed.connect(sync_window)
	sync_window()

func sync_window():
	if OS.get_name()=="macOS" and DisplayServer.get_name()!="headless":
		var window:=get_window()
		window.extend_to_title=view.is_visible_in_tree() and not view.reference.visible
		window.keep_title_visible=false

func drag_window(event:InputEvent):
	if event is InputEventMouseButton and event.pressed and event.button_index==MOUSE_BUTTON_LEFT:
		if event.double_click:
			var w:=get_window()
			w.mode=Window.MODE_WINDOWED if w.mode==Window.MODE_MAXIMIZED else Window.MODE_MAXIMIZED
		else:
			get_window().start_drag()

func title_menu(header:Control):
	header.add_child(file_menu)
	file_menu.set_anchors_and_offsets_preset(Control.PRESET_CENTER)
	file_menu.grow_horizontal=Control.GROW_DIRECTION_BOTH
	file_menu.grow_vertical=Control.GROW_DIRECTION_BOTH
	file_menu.icon=Icons.get_icon("down",18)
	file_menu.icon_alignment=HORIZONTAL_ALIGNMENT_RIGHT
	file_menu.focus_mode=Control.FOCUS_ALL
	file_menu.tooltip_text="File and project menu"
	file_menu.clip_text=true
	app.paint(file_menu,false)
	file_menu.add_theme_font_size_override("font_size",19)
	file_menu.add_theme_color_override("font_color",app.INK)
	file_menu.add_theme_stylebox_override("normal",app.skin(Color.TRANSPARENT,8,10,6))
	var menu:=file_menu.get_popup()
	menu.prefer_native_menu=true
	menu.id_pressed.connect(file_action)
	view.controls.append(file_menu)

func populate_menu():
	var menu:=file_menu.get_popup()
	menu.clear()
	menu.add_item("Home",20)
	menu.add_item("New…",21)
	menu.add_item("Open…",22)
	if view.suite.from_disk():
		menu.add_item("Part properties…",23)
		return
	menu.add_separator("Examples")
	for i in 5:
		menu.add_item(["Sensor plate","Bridge example","Island pocket","Motion check","Repeat job"][i],i+1)

func file_action(id:int):
	match id:
		20: view.home.start()
		21: view.home.new_part()
		22: view.choose()
		23: view.suite.show_properties()
		_: view.pick_example(id-1)

func rename_document(name_text:String):
	populate_menu()
	file_menu.text=name_text
	file_menu.tooltip_text=name_text
	var font:=file_menu.get_theme_font("font")
	file_menu.custom_minimum_size=Vector2(clampf(font.get_string_size(name_text,HORIZONTAL_ALIGNMENT_LEFT,-1,19).x+55,130,440),38)
	file_menu.size=file_menu.custom_minimum_size
	var half:=file_menu.size*0.5
	file_menu.offset_left=-half.x
	file_menu.offset_right=half.x
	file_menu.offset_top=-half.y
	file_menu.offset_bottom=half.y

func update_menu():
	var menu:=options.get_popup()
	menu.set_item_disabled(0,view.surfaces or view.selected<0 or view.motion.visible or view.planner.visible)
	menu.set_item_disabled(1,not view.plan_button.visible or not view.inspector.visible)
	menu.set_item_text(3,"Hide edges" if scene.lines.visible else "Show edges")
	menu.set_item_disabled(3,view.motion.visible)
	menu.set_item_text(5,"Connect agent…" if agent.folder.is_empty() else "Agent session…")
	menu.set_item_disabled(5,agent.folder.is_empty() and (view.motion.visible or not view.planner.available()))

func context_action(id:int):
	view.suite.review.leave()
	match id:
		0: view.cutters.open()
		1: view.planner.open()
		2: scene.detail()
		3: view.toggle_edges()
		4: view.close_view()
		5: agent.open()

func build_dock(workspace:Control):
	dock=PanelContainer.new()
	workspace.add_child(dock)
	dock.add_theme_stylebox_override("panel",shell(14,6))
	dock.set_anchors_and_offsets_preset(Control.PRESET_CENTER_BOTTOM)
	dock.grow_horizontal=Control.GROW_DIRECTION_BOTH
	dock.grow_vertical=Control.GROW_DIRECTION_BEGIN
	dock.offset_bottom=-32
	var bar:HBoxContainer=app.row(dock,11)
	dock_bar=bar
	scene.resized.connect(adapt_dock)
	view.motion.build_transport(bar)
	view.motion.transport.visibility_changed.connect(adapt_dock,CONNECT_DEFERRED)
	modes.append(button(bar,"pointer","Select features",set_mode.bind(false)))
	bar.add_child(VSeparator.new())
	modes.append(button(bar,"orbit","Orbit only. Shift-drag to pan.",set_mode.bind(true)))
	modes.append(button(bar,"fit","Fit part   F",scene.fit))
	modes.append(button(bar,"cube","Standard views",Callable(),views))
	for b in modes:
		b.custom_minimum_size=Vector2(65,42)
		b.add_theme_constant_override("icon_max_width",26)
	var menu:=views.get_popup()
	menu.prefer_native_menu=true
	for name in ["Isometric    1","Top    2","Front    3","Zoom to selection    D"]:
		menu.add_item(name,menu.item_count)
	menu.id_pressed.connect(func(id:int):
		if id==3: scene.detail()
		else: scene.preset(id))
	set_mode(false)

func adapt_dock():
	var compact:bool=view.motion.transport.visible and scene.size.x<930
	view.motion.slider.custom_minimum_size.x=145 if compact else 235
	dock_bar.add_theme_constant_override("separation",7 if compact else 11)
	for b in modes:
		b.custom_minimum_size.x=48 if compact else 65

func set_mode(orbit:bool):
	scene.orbit_only=orbit
	scene.mouse_default_cursor_shape=Control.CURSOR_DRAG if orbit else Control.CURSOR_ARROW
	for i in 2:
		modes[i].add_theme_stylebox_override("normal",app.skin(Color("e6e6e8") if orbit==(i==1) else Color.TRANSPARENT,9,6,4))

func build_card(workspace:Control):
	workspace.add_child(leader)
	leader.mouse_filter=Control.MOUSE_FILTER_IGNORE
	leader.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	leader.draw.connect(draw_leader)
	workspace.add_child(card)
	card.hide()
	card.custom_minimum_size.x=304
	card.add_theme_stylebox_override("panel",shell(17,19))
	var stack:VBoxContainer=app.column(card,11)
	var top:HBoxContainer=app.row(stack,10)
	mark=TextureRect.new()
	top.add_child(mark)
	mark.modulate=app.INK
	mark.stretch_mode=TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	heading=app.text(top,"",20)
	heading.size_flags_horizontal=Control.SIZE_EXPAND_FILL
	var close:=button(top,"close","Dismiss selection   Esc",dismiss)
	close.custom_minimum_size=Vector2(28,28)
	close.icon=Icons.get_icon("close",20)
	var line:=ColorRect.new()
	stack.add_child(line)
	line.color=app.LINE
	line.custom_minimum_size.y=1
	for i in 2:
		var row:HBoxContainer=app.row(stack,14)
		var label:Label=app.text(row,"",17)
		label.size_flags_horizontal=Control.SIZE_EXPAND_FILL
		facts.append([label,app.text(row,"",17)])
	warning=app.text(stack,"",14,app.ALERT,true)
	warning.custom_minimum_size.x=262
	warning.size.x=262
	warning.minimum_size_changed.connect(card.reset_size)
	var space:=Control.new()
	space.custom_minimum_size.y=1
	stack.add_child(space)
	action=app.action(stack,"",primary,true)
	action.custom_minimum_size.y=48
	action.add_theme_font_size_override("font_size",18)
	action.add_theme_stylebox_override("normal",app.skin(Color("2b2c2f"),10,17,10))
	action.alignment=HORIZONTAL_ALIGNMENT_LEFT
	key_hint=app.text(action,"C",16,Color.WHITE)
	key_hint.horizontal_alignment=HORIZONTAL_ALIGNMENT_CENTER
	key_hint.add_theme_stylebox_override("normal",app.skin(Color(1,1,1,0.17),6,6,3))
	key_hint.set_anchors_and_offsets_preset(Control.PRESET_CENTER_RIGHT)
	key_hint.offset_right=-14
	key_hint.offset_left=-43
	key_hint.offset_top=-14
	key_hint.offset_bottom=14
	key_hint.mouse_filter=Control.MOUSE_FILTER_IGNORE
	card.resized.connect(place)

func primary():
	if view.surfaces:
		toggle_inspector()
	else:
		view.cutters.open()

func update_content():
	dismissed=false
	var model:Dictionary=view.measurements.model
	var feature:Dictionary=model.item
	heading.text=model.title
	mark.texture=Icons.get_icon("slot" if feature.kind=="Slot" else ("hole" if feature.has("diameter") else "pocket"),28)
	var pairs:Array=model.facts
	var depth:Array=pairs[1]
	for pair in pairs:
		if pair[0] in ["Depth","Wall span"]:
			depth=pair
		if pair[0]=="Floor gap":
			depth=pair
	var entries:=[pairs[0],depth]
	for i in 2:
		facts[i][0].text="Size" if entries[i][0] in ["Length × width","XY span"] else entries[i][0]
		facts[i][1].text=entries[i][1]
	var caution:String="" if view.surfaces else view.warnings(feature)
	warning.text=caution
	warning.visible=not caution.is_empty()
	action.text="Inspect face" if view.surfaces else "Compare tools"
	key_hint.text="I" if view.surfaces else "C"
	card.reset_size()
	sync()

func dismiss():
	if not panel.visible:
		dismissed=true
		scene.selection_visible=false
		scene.update_view()
		place()

func toggle_inspector():
	view.suite.review.leave()
	if view.reader.pid>0:
		return
	if view.cutters.visible:
		view.cutters.leave()
	elif view.planner.visible:
		view.planner.leave()
	elif view.motion.visible:
		view.motion.inspect()
	else:
		detailed=not detailed
		dismissed=false
		sync()
		if detailed:
			view.items.grab_focus()
		else:
			sidebar.grab_focus()

func sync():
	panel.visible=detailed or not view.inspector.visible
	panel.get_parent().visible=panel.visible
	view.suite.sync()
	scene.selection_visible=not dismissed or panel.visible
	scene.clean_canvas=not panel.visible
	footer.visible=panel.visible or busy or last_color in [app.ALERT,app.GOLD] or view.reference.visible
	scene.update_view()
	place()

func place():
	var show_card:bool=not (dismissed or panel.visible or view.selected<0 or busy)
	var rect:=Rect2(Vector2.ZERO,scene.size)
	if show_card and scene.size.x>0:
		location=scene.camera.unproject_position(scene.target)
		show_card=rect.has_point(location)
	card.visible=show_card
	leader.visible=show_card
	if not show_card:
		return
	var gap:=clampf(scene.size.x*0.15,70,220)
	var left:bool=location.x<scene.size.x/2 or scene.size.x-location.x<card.size.x+70
	if location.x<card.size.x+70:
		left=false
	var x:=location.x-card.size.x-gap if left else location.x+gap
	card.position=Vector2(clampf(x,18,scene.size.x-card.size.x-18),
		clampf(location.y-card.size.y*0.43,16,maxf(16,scene.size.y-card.size.y-103)))
	leader.queue_redraw()

func draw_leader():
	var rect:=card.get_rect()
	var side:=1.0 if location.x>rect.end.x else -1.0
	var p:=Vector2(rect.end.x if side>0 else rect.position.x,clampf(location.y,rect.position.y+27,rect.end.y-27))
	var tip:=p+Vector2(15*side,0)
	leader.draw_line(tip,location,Color(0.15,0.15,0.17,0.18),3.5,true)
	leader.draw_line(tip,location,Color.WHITE,2,true)
	leader.draw_circle(location,7,Color.WHITE,true,-1,true)
	leader.draw_circle(location,4,Color("13564e"),true,-1,true)
	leader.draw_colored_polygon(PackedVector2Array([p+Vector2(-side,-14),tip,p+Vector2(-side,14)]),Color("fbfbfc"))
