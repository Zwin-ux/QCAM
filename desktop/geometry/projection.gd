extends Control
## Compare distances along the tool axis. Diameters are schematic.
var result:={}
const INK:=Color("23272b")
const MUTED:=Color("58646c")

func _draw():
	if result.is_empty():
		return
	var values:=[result.planned_mm,result.inputs.observed]
	var planned:=0.0 if values[0]==null else float(values[0])
	var scale:=minf((size.y-98)/maxf(planned,float(values[1])),16.0)
	var base:=size.y-34
	var accent:=Color("bc432b") if result.state=="changed" else Color("166f61")
	var font:=get_theme_default_font()
	for i in 2:
		var x:=size.x*(0.22+0.5*i)
		var tint:=MUTED if i==0 else accent
		draw_string(font,Vector2(x-74,22),["Planned","Recorded"][i],HORIZONTAL_ALIGNMENT_CENTER,148,15,MUTED)
		if values[i]==null:
			draw_string(font,Vector2(x-74,base-30),"Unknown",HORIZONTAL_ALIGNMENT_CENTER,148,16,MUTED)
			continue
		var nose:=base-scale*float(values[i])
		draw_rect(Rect2(x-9,nose,18,base-nose),Color("98a6ad"))
		for j in 4:
			draw_line(Vector2(x-9+4*j,nose),Vector2(x-9+4*j,base),Color(1,1,1,0.13),3)
		draw_rect(Rect2(x-39,nose-31,78,24),INK)
		draw_rect(Rect2(x-32,nose-7,64,7),Color("465058"))
		draw_line(Vector2(x-42,base),Vector2(x+60,base),MUTED,1)
		draw_line(Vector2(x+38,nose),Vector2(x+60,nose),tint,1)
		draw_line(Vector2(x+53,nose),Vector2(x+53,base),tint,1.5)
		for y in [nose,base]:
			draw_circle(Vector2(x+53,y),3,tint,true,-1,true)
		draw_string(font,Vector2(x-86,base+24),values[i]+" mm",HORIZONTAL_ALIGNMENT_CENTER,172,18,tint)
	if values[0]!=null:
		draw_dashed_line(Vector2(size.x*0.22+63,base-planned*scale),Vector2(size.x*0.72-42,base-planned*scale),MUTED,1,4)
