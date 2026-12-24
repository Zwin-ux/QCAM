extends Tree
## One selectable row per result. Keep source order and tool identity through
## sorting, keyboard navigation and re-selection after a measurement changes.
signal picked(index:int)
var entries:Array[TreeItem]=[]
var item_count:int:
	get: return entries.size()
var selecting:=false
var current:=-1

func build(app,stretch:=0):
	columns=3
	hide_root=true
	hide_folding=true
	select_mode=Tree.SELECT_ROW
	allow_reselect=false
	size_flags_vertical=SIZE_EXPAND_FILL
	scroll_horizontal_enabled=false
	for i in 3:
		set_column_expand(i,true)
		set_column_expand_ratio(i,5 if i==stretch else (5 if i==2 else 3))
		set_column_clip_content(i,true)
	add_theme_stylebox_override("panel",app.skin(Color.TRANSPARENT,8,7,4))
	add_theme_stylebox_override("focus",app.focus_ring())
	for key in ["selected","selected_focus","hovered_selected","hovered_selected_focus"]:
		add_theme_stylebox_override(key,app.skin(Color("e3eeec"),7,6,4))
	add_theme_stylebox_override("hovered",app.skin(app.RAISED,7,6,4))
	add_theme_constant_override("v_separation",8)
	add_theme_constant_override("h_separation",6)
	add_theme_constant_override("inner_margin_left",8)
	add_theme_constant_override("inner_margin_right",8)
	add_theme_font_size_override("font_size",15)
	add_theme_color_override("font_color",app.INK)
	add_theme_color_override("font_selected_color",app.INK)
	add_theme_color_override("guide_color",Color.TRANSPARENT)
	item_selected.connect(func():
		if not selecting and get_selected():
			current=get_selected().get_index()
			picked.emit(current))
	reset()

func reset():
	current=-1
	entries.clear()
	clear()
	create_item()

func append(cells:Array,tint:Color,tip:String="",identity=null):
	var entry:=create_item(get_root())
	entries.append(entry)
	entry.set_metadata(0,identity)
	for col in 3:
		entry.set_text(col,cells[col])
		entry.set_tooltip_text(col,tip if tip else "   ".join(cells))
	entry.set_text_alignment(2,HORIZONTAL_ALIGNMENT_RIGHT)
	entry.set_custom_color(2,tint)

func get_item_metadata(i:int):
	return entries[i].get_metadata(0)

func focus_row(i:int):
	current=i
	selecting=true
	entries[i].select(0)
	selecting=false
	ensure_cursor_is_visible()

# Keep row navigation inside the results, even when a text field is next
# in the window's directional focus order. Tab still moves to that field.
func _input(event:InputEvent):
	if not has_focus() or entries.is_empty() or not event is InputEventKey or not event.pressed:
		return
	if event.keycode in [KEY_DOWN,KEY_UP] and not event.is_command_or_control_pressed():
		var index:=clampi(current+(1 if event.keycode==KEY_DOWN else -1),0,item_count-1)
		get_viewport().set_input_as_handled()
		if index!=current:
			focus_row(index)
			picked.emit(index)
