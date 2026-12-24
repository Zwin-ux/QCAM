extends VBoxContainer
## A bounded renderer for the selection model. Keep controls alive so
## keyboard navigation and the surrounding layout survive selection changes.
const Model=preload("res://geometry/selection_model.gd")
var view
var scene
var model:={}
var heading:Label
var caption:Label
var art:=Control.new()
var grid:VBoxContainer
var facts:=[]
var actions:=[]
var text:=""
var projection:=PackedVector2Array()
var toggled:=""

func build(parent):
	view=parent
	scene=parent.scene
	var app=parent.app
	add_theme_constant_override("separation",9)
	var head:HBoxContainer=app.row(self,12)
	head.add_child(art)
	art.custom_minimum_size=Vector2(94,62)
	art.mouse_filter=Control.MOUSE_FILTER_IGNORE
	art.draw.connect(draw_diagram)
	var titles:VBoxContainer=app.column(head,3)
	titles.size_flags_horizontal=SIZE_EXPAND_FILL
	titles.alignment=BoxContainer.ALIGNMENT_CENTER
	heading=app.text(titles,"",20,app.INK,true)
	caption=app.text(titles,"",14,app.DIM,true)
	grid=app.column(self,4)
	var bar:HBoxContainer=app.row(self,3)
	for i in 2:
		var button:Button=app.action(bar,"",perform.bind(i))
		button.size_flags_horizontal=SIZE_EXPAND_FILL
		actions.append(button)

func reserve_rows(count:int):
	var app=view.app
	while facts.size()<count:
		var line:HBoxContainer=app.row(grid,8)
		var name_label:Label=app.text(line,"",15,app.DIM)
		var value:Label=app.text(line,"",15,app.INK,true)
		value.horizontal_alignment=HORIZONTAL_ALIGNMENT_RIGHT
		value.size_flags_horizontal=SIZE_EXPAND_FILL
		facts.append([line,name_label,value])

func reset():
	model={}
	projection.clear()
	text=""
	toggled=""
	heading.text="No matches"
	caption.text="Use Faces for surface dimensions."
	art.hide()
	for row in facts:
		row[0].hide()
	for button in actions:
		button.hide()

func present(index:int):
	model=Model.compose(view,index)
	toggled=""
	heading.text=model.title
	caption.text=model.description
	projection.clear()
	if model.diagram=="projection":
		project_face(model.face)
	art.visible=model.diagram=="bore" or not projection.is_empty()
	art.queue_redraw()
	var values:=PackedStringArray()
	reserve_rows(model.facts.size())
	for i in facts.size():
		var row:Array=facts[i]
		row[0].visible=i<model.facts.size()
		if row[0].visible:
			var pair:Array=model.facts[i]
			row[1].text=pair[0]
			row[2].text=pair[1]
			values.append(pair[0]+"    "+pair[1])
	text="\n".join(values)
	tooltip_text=text
	for i in actions.size():
		var button:Button=actions[i]
		button.visible=i<model.actions.size()
		if button.visible:
			button.text=model.actions[i][1]
			button.tooltip_text="Same nominal dimensions only. Review each position separately." if model.actions[i][0]=="group" else ""
			view.app.paint(button,false)

func project_face(index:int):
	var f:Dictionary=view.part.faces[index]
	if not f.has("normal") or f.count>6000 or f.count<3:
		return
	var n:Vector3=scene.point(f.normal).normalized()
	var u:=Vector3.RIGHT if absf(n.y)>0.9999 else Vector3.UP.cross(n).normalized()
	var v:=n.cross(u)
	var bounds:=Rect2()
	for k in range(int(f.start),int(f.start+f.count)):
		var vertex:Vector3=scene.vertices[scene.indices[k]]
		var p:=Vector2(vertex.dot(u),vertex.dot(v))
		if projection.is_empty():
			bounds.position=p
		else:
			bounds=bounds.expand(p)
		projection.append(p)
	if minf(bounds.size.x,bounds.size.y)<0.000001:
		projection.clear()
		return
	var ratio:=minf(76/bounds.size.x,46/bounds.size.y)
	for i in projection.size():
		projection[i]=(projection[i]-bounds.get_center())*ratio

func draw_diagram():
	if model.is_empty():
		return
	var mid:=art.size*0.5
	var tint:=Color("168673")
	art.draw_style_box(view.app.skin(Color("e5f4f0"),9,0,0),Rect2(Vector2.ZERO,art.size))
	if model.diagram=="bore":
		var f:Dictionary=model.item
		var scale:=minf(54/f.diameter,37/f.depth)
		var x:float=f.diameter*scale*0.5
		var y:float=f.depth*scale*0.5
		for side in [-1.0,1.0]:
			var p:=mid+Vector2(side*x,-y)
			art.draw_line(p,p+Vector2(10*side,0),tint,2,true)
			art.draw_line(p,p+Vector2(0,y*2),tint,2,true)
			if f.kind=="Through hole":
				art.draw_line(p+Vector2(0,y*2),p+Vector2(10*side,y*2),tint,2,true)
		if f.kind=="Blind hole":
			art.draw_line(mid+Vector2(-x,y),mid+Vector2(x,y),tint,2,true)
		art.draw_dashed_line(mid-Vector2(0,y+6),mid+Vector2(0,y+6),tint,1,3)
	else:
		for i in range(0,projection.size(),3):
			art.draw_colored_polygon(PackedVector2Array([mid+projection[i],mid+projection[i+1],mid+projection[i+2]]),tint)

func perform(i:int):
	if not view.inspector.visible or view.reader.pid>0 or i>=model.get("actions",[]).size():
		return
	var key:String=model.actions[i][0]
	if toggled==key:
		view.select(view.selected)
		scene.preset(0)
		return
	var index:int=view.selected
	var f:Dictionary=model.item
	if key=="parent":
		view.show_list(false,view.lookup[index])
		return
	# Restore the single-selection highlight before applying another lens.
	view.select(index)
	var target:Vector3=scene.target
	match key:
		"normal":
			scene.look_from(scene.point(f.normal),target)
		"opening","reverse":
			var axis:Vector3=scene.point(f.axis).normalized()
			if key=="reverse":
				target-=axis*f.depth/scene.diagonal
				axis=-axis
				scene.caption="Opposite end   ·   "+view.short_size(f)
			scene.look_from(axis,target)
		"floor","gap":
			scene.look_from(Vector3.UP,target)
		"track":
			var line:=[]
			for xy in f.ends_xy:
				line.append(scene.local_point([xy[0],xy[1],f.center[2]-f.depth]))
			scene.track=[[line[0],line[1],false]]
			scene.caption=""
			scene.look_from(Vector3.UP,(line[0]+line[1])*0.5)
		"obstruction":
			var hit:Dictionary=view.obstruction(f)
			var a:Vector3=scene.local_point(hit.start)
			var b:Vector3=scene.local_point(hit.hit)
			var side:=Vector3.BACK if absf((b-a).normalized().z)<0.9 else Vector3.RIGHT
			scene.look_from(side,(a+b)*0.5)
		"group":
			var ids:=[]
			for id in model.group:
				ids.append_array(view.part.features[id].faces)
			scene.highlight(ids,f.center,"%d with matching dimensions"%model.group.size())
			scene.preset(0)
		"detail":
			scene.detail()
	toggled=key
	actions[i].text="Reset view"
	view.app.paint(actions[i],true)
