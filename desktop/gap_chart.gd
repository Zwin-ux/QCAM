extends Control

# Compare the two signed separations at the same scale. A positive gap can
# still fall below the shop's minimum. Never show unmeasured data as zero.
var row:={}
var required
const INK:=Color("272f32")
const DIM:=Color("606568")
const HOLD:=Color("b13c25")
const CLEAR:=Color("00795d")
const RULE:=Color("a6afb3")

func compare(tool:Dictionary,minimum):
	row=tool
	required=minimum
	visible=row.gap_actual!=null
	queue_redraw()

func label(x:float,y:float,w:float,s:String,color:Color,align:=HORIZONTAL_ALIGNMENT_LEFT):
	draw_string(get_theme_default_font(),Vector2(x,y),s,align,w,14,color)

func _draw():
	if row.is_empty() or row.gap_actual==null or size.x<450:
		return
	var card:=StyleBoxFlat.new()
	card.bg_color=Color.WHITE
	card.set_corner_radius_all(8)
	draw_style_box(card,Rect2(Vector2.ZERO,size))
	var zero:=size.x/2
	var half:=zero-125
	var extent:=maxf(absf(row.gap_actual),absf(row.gap_plan))
	if required!=null:
		extent=maxf(extent,required)
	var unit:=half/maxf(extent,0.001)
	label(16,25,zero-24,"Jaw clearance (mm)",INK)
	label(zero+12,25,zero-28,"Minimum   %s mm"%required if required!=null else "See setup notes",DIM,HORIZONTAL_ALIGNMENT_RIGHT)
	label(zero-65,25,130,"Contact",DIM,HORIZONTAL_ALIGNMENT_CENTER)
	for i in range(2):
		var y:=58.0+42*i
		var n:float=row.gap_plan if i==0 else row.gap_actual
		var color:=HOLD if n<=0 or (required!=null and n<required) else (CLEAR if required!=null else INK)
		label(16,y+5,99,"Planned" if i==0 else "Measured",INK)
		draw_rect(Rect2(zero-half,y-6,2*half,12),Color("eff1f2"))
		draw_rect(Rect2(zero+minf(n,0)*unit,y-6,maxf(1,absf(n)*unit),12),color)
		label(size.x-120,y+5,104,"%+.3f"%n,color,HORIZONTAL_ALIGNMENT_RIGHT)
	draw_line(Vector2(zero,36),Vector2(zero,120),RULE,1.5,true)
	if required!=null:
		var threshold:float=zero+required*unit
		draw_dashed_line(Vector2(threshold,36),Vector2(threshold,120),INK,1.5,4,true,true)
