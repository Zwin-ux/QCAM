extends Control

# All dimensions project into the same SubViewport as the tool, including
# when the operator moves or zooms the orthographic section.
const INK:=Color("24343e")
const PAPER:=Color("fcfdfef5")
const RED:=Color("af3621")
var cell
var result:Dictionary
var cutter_diameter:=0.0
var at_endpoint:=true

func attach(view:Control,model):
	cell=model
	view.add_child(self)
	mouse_filter=Control.MOUSE_FILTER_IGNORE
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	view.resized.connect(queue_redraw)

func project(x:float,height:float) -> Vector2:
	return cell.camera.unproject_position(Vector3(x,height,0))*size/cell.get_viewport().get_visible_rect().size

func caption(center:Vector2,label:String,ink:Color):
	var font:=get_theme_default_font()
	var extent:=font.get_string_size(label,HORIZONTAL_ALIGNMENT_LEFT,-1,15)
	var box:=Rect2((center-extent/2).round(),extent)
	var style:=StyleBoxFlat.new()
	style.bg_color=PAPER
	style.set_corner_radius_all(6)
	draw_style_box(style,box.grow_individual(8,5,8,5))
	draw_string(font,box.position+Vector2(0,font.get_ascent(15)),label,HORIZONTAL_ALIGNMENT_LEFT,-1,15,ink)

func on_screen(pos:Vector3) -> Vector2:
	return cell.camera.unproject_position(pos)*size/cell.get_viewport().get_visible_rect().size

func show_pocket():
	var shell=cell.enclosure
	var p:Vector3=shell.CENTERS[shell.focus_index]
	if cell.camera.is_position_behind(p) or cell.pitch<0.75:
		return
	var mid:=on_screen(p)
	var bounds:=Rect2(Vector2(8,8),size-Vector2(16,16))
	if not bounds.has_point(mid):
		return
	# Project real circumference points. Avoid screen-space radius estimates
	# in the perspective detail view.
	var direction:=1.0 if mid.x<size.x*0.5 else -1.0
	var point:=on_screen(p+Vector3(direction*shell.DIAMETER/2,0,0))
	var anchor:=point+Vector2(direction*112,-44)
	if bounds.encloses(Rect2(anchor-Vector2(86,18),Vector2(172,36))) and bounds.has_point(point):
		draw_line(point,anchor,INK,1.5,true)
		draw_circle(point,3.5,INK,true,-1,true)
		caption(anchor,"P%d    Ø%s mm"%[shell.focus_index+1,shell.DIAMETER],INK)
	if cell.mode==5 and cutter_diameter>0 and cutter_diameter<=40:
		var edge:=on_screen(p+Vector3(-direction*cutter_diameter/2,0.32,0))
		var tool_anchor:=edge+Vector2(-direction*120,61)
		var color:=INK if cutter_diameter<shell.DIAMETER else RED
		if bounds.encloses(Rect2(tool_anchor-Vector2(100,18),Vector2(200,36))) and bounds.has_point(edge):
			draw_line(edge,tool_anchor,color,1.5,true)
			draw_circle(edge,3.5,color,true,-1,true)
			caption(tool_anchor,"Cutter   Ø%s mm"%cutter_diameter,color)

func _draw():
	if not is_instance_valid(cell) or size.x<200 or not cell.camera.is_inside_tree():
		return
	if cell.mode in [4,5]:
		show_pocket()
	if cell.mode!=2:
		var origin:=Vector2(57,size.y-54)
		draw_circle(origin,42,Color("f9fbfcdf"),true,-1,true)
		for item in [[Vector3.RIGHT,"X",Color("a44339")],[Vector3.FORWARD,"Y",Color("247b58")],[Vector3.UP,"Z",Color("3c638f")]]:
			var axis:Vector3=cell.camera.global_basis.inverse()*item[0]
			var d:=Vector2(axis.x,-axis.y)
			if d.length()<0.23:
				continue
			draw_line(origin,origin+d*23,item[2],2,true)
			draw_string(get_theme_default_font(),origin+d*29+Vector2(-4,4),item[1],HORIZONTAL_ALIGNMENT_LEFT,-1,13,item[2])
		return
	if not at_endpoint or not cell.preview or not result.has("measured"):
		return
	var depth:float=cell.parameters.depth
	var top:=project(-45,0)
	var floor_point:=project(-45,-depth)
	if top.x>90 and top.x<size.x-90 and top.y>15 and floor_point.y<size.y-15 and floor_point.y-top.y>40:
		draw_line(top,floor_point,INK,1.5,true)
		for p in [top,floor_point]:
			draw_line(p-Vector2(7,0),p+Vector2(7,0),INK,1.5,true)
		caption((top+floor_point)/2,"Depth %s mm"%depth,INK)
	var gap:float=result.planned if cell.nominal else result.measured
	var issue:bool=gap<cell.parameters.margin
	var color:=RED if issue else INK
	var tip:=project(12,cell.h)
	if not Rect2(Vector2(16,16),size-Vector2(32,32)).has_point(tip):
		return
	var center:=Vector2(clampf(tip.x+127,115,size.x-115),clampf(tip.y-105,36,size.y-36))
	var delta:=center-tip
	if delta.length()<68:
		return
	draw_circle(tip,4,color,true,-1,true)
	draw_line(tip,center,color,1.5,true)
	var label:="Jaw contact" if gap==0 else "%.3f mm %s"%[absf(gap),"overlap" if gap<0 else "gap"]
	caption(center,label,color)
