extends Control

# The line is scaled to include the typed measurement and both limits.
var reading:={}
var tolerance:=0

func update_reading(value:Dictionary,limit:int):
	reading=value
	tolerance=limit
	queue_redraw()

func _draw():
	if reading.is_empty() or size.x<240:
		return
	var ink:=Color("2d343a")
	var green:=Color("00795d")
	var accent:=green if reading.excess==0 else Color("bb3926")
	var mid:=size.x/2
	var scale_x:float=(mid-22)/maxf(tolerance*1.65,absf(reading.delta))
	var width:=scale_x*tolerance
	var measured:float=mid+scale_x*reading.delta
	var y:=26.0
	var font:=get_theme_default_font()
	draw_line(Vector2(8,y),Vector2(size.x-8,y),Color("cdd2d5"),2,true)
	draw_rect(Rect2(mid-width,y-7,width*2,14),Color("c9ebdf"))
	for x in [mid-width,mid+width]:
		draw_line(Vector2(x,y-9),Vector2(x,y+9),green,1.5,true)
	draw_line(Vector2(mid,y-12),Vector2(mid,y+12),ink,1.5,true)
	draw_circle(Vector2(measured,y),8,Color.WHITE,true,-1,true)
	draw_circle(Vector2(measured,y),5.5,accent,true,-1,true)
	var span:=size.x/3
	for i in range(3):
		var s:="%.3f"%((reading.target+(i-1)*tolerance)/1000.0)
		draw_string(font,Vector2(i*span,59),["Low  ","Target  ","High  "][i]+s,HORIZONTAL_ALIGNMENT_CENTER,span,13,ink)
