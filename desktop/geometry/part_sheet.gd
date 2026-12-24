extends Control
## Two orthographic projections of STEP edge polylines. Hidden edges are
## deliberately included. Feature positions use the source opening centres.
signal picked(index:int)
var view
var drawing_lines:=[]
var pins:=PackedVector2Array()
var datum:=-1
var inch:=false
var scale_factor:=1.0
var factor:=1.0
var paper:=Vector2(760,760)
var projected:=Vector2.ZERO
var front_y:=0.0

func format_mm(value:float) -> String:
	return view.mm(value/25.4 if inch else value)+(" in" if inch else " mm")

func position(x:float,y:float) -> Vector2:
	var b:Array=view.part.bounds
	return projected+Vector2(x-b[0],b[4]-y)*scale_factor

func project(parent):
	view=parent
	drawing_lines.clear()
	pins.clear()
	var part:Dictionary=view.part
	var lengths:Array=part.size
	scale_factor=minf(590.0/lengths[0],456.0/(lengths[1]+lengths[2]))
	var span:=Vector2(lengths[0],lengths[1])*scale_factor
	projected=Vector2((paper.x-span.x)*0.5,154+(456-(lengths[1]+lengths[2])*scale_factor)*0.5)
	front_y=projected.y+span.y+77
	for f in part.features:
		pins.append(position(f.center[0],f.center[1]))
	var top:=PackedVector2Array()
	var front:=PackedVector2Array()
	for id in part.edges:
		var n:=int(id)*3
		var p:=position(part.vertices[n],part.vertices[n+1])
		top.append(p)
		front.append(Vector2(p.x,front_y+(part.bounds[5]-part.vertices[n+2])*scale_factor))
	drawing_lines=[top,front]
	queue_redraw()

func spacing(index:int) -> String:
	if datum<0 or datum>=pins.size() or index<0 or index>=pins.size():
		return ""
	if index==datum:
		return "Select a second opening."
	var a:Array=view.part.features[datum].center
	var b:Array=view.part.features[index].center
	var dx:float=b[0]-a[0]
	var dy:float=b[1]-a[1]
	return "XY spacing   "+format_mm(sqrt(dx*dx+dy*dy))+"\nΔX   "+format_mm(dx)+"     ΔY   "+format_mm(dy)

func _gui_input(event:InputEvent):
	if event is InputEventMouseButton and event.pressed and event.button_index==MOUSE_BUTTON_LEFT:
		var point:Vector2=(event.position-size*0.5)/factor+paper*0.5
		var nearest:=-1
		var distance:=18.0
		for i in pins.size():
			var d:=pins[i].distance_to(point)
			if d<distance:
				nearest=i
				distance=d
		if nearest>=0:
			picked.emit(nearest)

func label(at:Vector2,words:String,color:Color,pt:int,center:=false):
	var font:=get_theme_default_font()
	var offset:=font.get_string_size(words,HORIZONTAL_ALIGNMENT_LEFT,-1,pt).x*0.5 if center else 0.0
	draw_string(font,at+Vector2(-offset,pt*0.33),words,HORIZONTAL_ALIGNMENT_LEFT,-1,pt,color)

func dimension(a:Vector2,b:Vector2,legend:String,vertical:bool):
	var ink:=Color("277867")
	var tick:=Vector2(6,6)
	for p in [a,b]:
		draw_line(p-tick,p+tick,ink,1.5,true)
	draw_line(a,b,ink,1.3,true)
	if vertical:
		draw_set_transform((size-paper*factor)*0.5+((a+b)/2-Vector2(19,0))*factor,-PI/2,Vector2.ONE*factor)
		label(Vector2.ZERO,legend,ink,16,true)
		draw_set_transform((size-paper*factor)*0.5,0,Vector2.ONE*factor)
	else:
		label((a+b)/2-Vector2(0,18),legend,ink,16,true)

func _draw():
	if drawing_lines.is_empty():
		return
	factor=minf((size.x-34)/paper.x,(size.y-26)/paper.y)
	if factor<=0:
		return
	draw_rect(Rect2(Vector2.ZERO,size),Color("f3f3f5"))
	var offset:Vector2=(size-paper*factor)*0.5
	draw_set_transform(offset,0,Vector2.ONE*factor)
	draw_rect(Rect2(Vector2.ZERO,paper),Color.WHITE)
	draw_rect(Rect2(Vector2.ZERO,paper),Color("d6d8dd"),false,1)
	var ink:=Color("314451")
	var dim:=Color("64737b")
	var green:=Color("007963")
	label(Vector2(32,35),"QCAM     ·     ORTHOGRAPHIC STUDY",ink,16)
	label(Vector2(616,35),"INCHES" if inch else "MILLIMETRES",dim,14)
	draw_line(Vector2(32,60),Vector2(728,60),Color("dbe0e2"))
	for line in drawing_lines:
		if not line.is_empty():
			draw_multiline(line,ink,1.45,true)
	var spans:Array=view.part.size
	var top:=projected-Vector2(0,31)
	var left:=projected-Vector2(30,0)
	dimension(top,top+Vector2(spans[0]*scale_factor,0),format_mm(spans[0]),false)
	dimension(left,left+Vector2(0,spans[1]*scale_factor),format_mm(spans[1]),true)
	dimension(Vector2(left.x,front_y),Vector2(left.x,front_y+spans[2]*scale_factor),format_mm(spans[2]),true)
	label(Vector2(projected.x,front_y-22),"FRONT",dim,13)
	var selected:int=view.selected if not view.surfaces else -1
	if datum>=0 and selected>=0 and selected!=datum:
		draw_dashed_line(pins[datum],pins[selected],green,2,6)
		var center:Vector2=(pins[datum]+pins[selected])*0.5-Vector2(0,21)
		var a:Array=view.part.features[datum].center
		var b:Array=view.part.features[selected].center
		var legend:=format_mm(Vector2(b[0]-a[0],b[1]-a[1]).length())
		var width:=get_theme_default_font().get_string_size(legend,HORIZONTAL_ALIGNMENT_LEFT,-1,16).x+16
		draw_rect(Rect2(center-Vector2(width/2,12),Vector2(width,24)),Color.WHITE)
		label(center,legend,green,16,true)
	for i in pins.size():
		if i==selected:
			continue
		draw_circle(pins[i],6,Color.WHITE,true,-1,true)
		draw_circle(pins[i],4,Color("cd7c21") if i==datum else green,true,-1,true)
	if selected>=0:
		draw_circle(pins[selected],14,green,true,-1,true)
		draw_circle(pins[selected],5,Color.WHITE,true,-1,true)
	draw_line(Vector2(32,702),Vector2(728,702),Color("dbe0e2"))
	label(Vector2(32,729),"TOP + FRONT     ·     All edges shown     ·     Reference only",dim,15)

func svg() -> String:
	if drawing_lines.is_empty():
		return ""
	var paths:=PackedStringArray()
	for lines in drawing_lines:
		for i in range(0,lines.size(),2):
			var a:Vector2=lines[i]
			var b:Vector2=lines[i+1]
			paths.append("M%.3f %.3fL%.3f %.3f"%[a.x,a.y,b.x,b.y])
	return '<svg viewBox="0 80 760 630" role="img" aria-label="Top and front projections, all edges"><path d="%s" fill="none" stroke="#304552" stroke-width="1.35"/></svg>'%"".join(paths)
