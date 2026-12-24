extends VBoxContainer
## Replay only the verified prefix. All collision and volume data come from
## the worker. Playback interpolates the tip and swaps stock at move boundaries.
var view
var app
var scene
var report:Dictionary
var layer:=Node3D.new()
var tool:=Node3D.new()
var billet:=Node3D.new()
var projections:=[]
var summary:Label
var explanation:Label
var dimensions:Label
var rows:=preload("res://geometry/check_table.gd").new()
var play:Button
var stock_button:Button
var slider:=HSlider.new()
var transport:HBoxContainer
var counter:Label
var pose:Label
var removal:Label
var index:=0
var playing:=false
var show_stock:=true
var state:=-1
var sections:={}
var progress:=0.0
var saved_edges:=true
var choices:=preload("res://geometry/motion_choices.gd").new()
var options:HBoxContainer
var find_tools:Button
var revise:Button
var job_bar:HBoxContainer
var plan_info:Label
var copy_job:Button

func build(parent):
	view=parent
	app=view.app
	scene=view.scene
	hide()
	set_process(false)
	scene.port.add_child(layer)
	layer.add_child(tool)
	layer.add_child(billet)
	add_theme_constant_override("separation",8)
	var header:HBoxContainer=app.row(self)
	app.text(header,"Simulation",20)
	app.gap(header)
	find_tools=app.action(header,"Find tools",toggle_choices,true)
	find_tools.tooltip_text="Compare Fusion tools on this path   ·   L"
	app.action(header,"Inspect part",inspect)
	dimensions=app.text(self,"",15,app.DIM,true)
	add_child(choices)
	choices.build(self)
	var strip:PanelContainer=app.frame(self,app.RAISED)
	strip.add_theme_stylebox_override("panel",app.skin(app.RAISED,8,3,3))
	options=app.row(strip,2)
	for i in 2:
		var button:Button=app.action(options,"",choose.bind(i))
		button.size_flags_horizontal=SIZE_EXPAND_FILL
		projections.append(button)
	var surface:PanelContainer=app.frame(self,app.DEEP)
	surface.add_theme_stylebox_override("panel",app.skin(app.DEEP,11,14,12))
	var box:VBoxContainer=app.column(surface,6)
	summary=app.text(box,"",19,app.INK,true)
	explanation=app.text(box,"",15,app.DIM,true)
	job_bar=app.row(self)
	plan_info=app.text(job_bar,"",14,app.DIM,true)
	plan_info.size_flags_horizontal=SIZE_EXPAND_FILL
	revise=app.action(job_bar,"Edit setup",edit_setup)
	copy_job=app.action(job_bar,"Copy path",copy_path)
	copy_job.tooltip_text="Copy the simulated .qsweep JSON to the clipboard"
	add_child(rows)
	rows.build(app,1)
	rows.custom_minimum_size.y=82
	rows.picked.connect(select)
	var bar:HBoxContainer=app.row(self,6)
	pose=app.text(bar,"",15,app.INK,true)
	pose.size_flags_horizontal=SIZE_EXPAND_FILL
	stock_button=app.action(bar,"",toggle_stock)
	removal=app.text(self,"",15,app.DIM,true)
	app.text(self,"Geometry only. No machining approval.",14,app.DIM)

func build_transport(dock:HBoxContainer):
	transport=app.row(dock,12)
	transport.hide()
	play=app.action(transport,"Replay",toggle_play,true)
	play.custom_minimum_size=Vector2(94,42)
	play.tooltip_text="Play or pause the checked moves   ·   R"
	transport.add_child(slider)
	slider.max_value=1000
	slider.step=0.1
	slider.custom_minimum_size=Vector2(235,38)
	slider.accessibility_name="Checked path position"
	slider.tooltip_text="One segment per move. Red marks first contact. Gray moves beyond it are unchecked."
	for key in ["slider","grabber_area","grabber_area_highlight"]:
		slider.add_theme_stylebox_override(key,StyleBoxEmpty.new())
	for key in ["grabber","grabber_highlight","grabber_disabled"]:
		slider.add_theme_icon_override(key,PlaceholderTexture2D.new())
	slider.add_theme_stylebox_override("focus",app.focus_ring())
	slider.value_changed.connect(scrub)
	slider.draw.connect(draw_path)
	counter=app.text(transport,"",15,app.INK)
	counter.custom_minimum_size.x=88
	counter.horizontal_alignment=HORIZONTAL_ALIGNMENT_CENTER
	transport.add_child(VSeparator.new())

# The rail includes unchecked moves for context. Clamp playback to the
# solver's first witness, including contact at the very start of a move.
func checked_end() -> float:
	var hit:Variant=report.moves.back().hit
	return report.moves.size()-1+float(hit.fraction) if hit!=null else float(report.moves.size())

func scrub(value:float):
	if report.is_empty():
		return
	pause()
	var at:=value/1000.0
	if at>=checked_end():
		jump(report.moves.size()-1,1.0)
		return
	var i:=maxi(0,ceili(at)-1)
	var hit:Variant=report.moves[i].hit
	jump(i,(at-i)/float(hit.fraction) if hit!=null else at-i)

func draw_path():
	if report.is_empty():
		return
	var y:=slider.size.y*0.5
	var w:float=(slider.size.x-14)/report.count
	var end:=checked_end()*w+7
	var x:float=minf(end,slider.value*0.001*w+7)
	var gap:=minf(3,w*0.15)
	for i in int(report.count):
		var left:=7+i*w
		var right:=left+w-gap
		slider.draw_line(Vector2(left,y),Vector2(right,y),app.LINE,6)
		if left<end:
			slider.draw_line(Vector2(left,y),Vector2(minf(right,end),y),Color("94bcb2"),6)
		if left<x:
			slider.draw_line(Vector2(left,y),Vector2(minf(right,x),y),app.GREEN,6)
	if report.moves.back().hit!=null:
		slider.draw_line(Vector2(end,y-11),Vector2(end,y+11),app.ALERT,3)
	slider.draw_circle(Vector2(x,y),8,Color.WHITE)
	slider.draw_circle(Vector2(x,y),6,app.ALERT if scene.contact else app.INK)

func empty(node:Node):
	for child in node.get_children():
		child.free()

func clear():
	choices.reset()
	transport.hide()
	options.show()
	find_tools.text="Find tools"
	if visible:
		scene.lines.visible=saved_edges
		scene.trajectory=[]
		scene.track=[]
		scene.contact=false
	pause()
	hide()
	layer.hide()
	empty(tool)
	empty(billet)
	for child in layer.get_children():
		if child!=tool and child!=billet:
			child.free()
	sections.clear()
	report={}
	scene.body.show()
	view.inspector.show()
	view.canvas.sync()

func inspect():
	if view.reader.pid>0:
		return
	var part:Dictionary=view.part.duplicate()
	var slot_index:=-1
	if part.has("plan"):
		slot_index=int(part.plan.slot)
		part.erase("plan")
		part.erase("plan_source")
		part.erase("cached_plan")
	else:
		part.stock_box=part.motion.stock
		part.fixture_boxes=part.motion.fixtures
		part.slot_inputs={"holder_diameter":part.motion.tool.holder_diameter,"holder_length":part.motion.tool.holder_length}
	part.erase("demo")
	part.erase("motion_id")
	part.erase("motion")
	part.erase("comparison")
	view.display(part,report.part)
	if slot_index>=0:
		view.select(slot_index)
	if view.canvas.detailed:
		view.items.grab_focus()

func edit_setup():
	if view.reader.pid<=0 and view.part.has("plan") and not choices.visible:
		inspect()
		view.planner.open()

func copy_path():
	if not view.part.has("plan") or choices.visible or report.moves.back().hit!=null:
		return
	DisplayServer.clipboard_set(view.part.plan.job)
	view.status("Copied simulation JSON. Save as a .qsweep file beside "+report.part+".",app.DIM)

func toggle_choices():
	if choices.visible:
		choices.leave()
	else:
		choices.enter()

func framing(extra:Array) -> Array:
	var job:Dictionary=view.part.motion
	var bounds:Array=job.stock.duplicate()
	var reach:float=job.tool.projection
	if view.part.has("comparison"):
		reach=maxf(reach,view.part.comparison.tool.projection)
		job=view.part.comparison if view.part.comparison.moves.size()>job.moves.size() else job
	var radius:float=maxf(job.tool.holder_diameter,maxf(job.tool.diameter,job.tool.shank_diameter))*0.5
	for run in extra:
		reach=maxf(reach,run.tool.projection)
		if run.moves.size()>job.moves.size():
			job=run
	for fixture in job.fixtures:
		for k in 3:
			bounds[k]=minf(bounds[k],fixture.bounds[k])
			bounds[k+3]=maxf(bounds[k+3],fixture.bounds[k+3])
	for move in job.moves:
		for p in [move.start,move.end]:
			for k in 3:
				bounds[k]=minf(bounds[k],p[k]-(radius if k<2 else 0.0))
				bounds[k+3]=maxf(bounds[k+3],p[k]+(radius if k<2 else reach+job.tool.holder_length))
	return bounds

func open():
	view.inspector.hide()
	view.canvas.sync()
	show()
	layer.show()
	transport.show()
	saved_edges=scene.lines.visible
	choices.prepare()
	frame_job([])
	options.visible=view.part.has("comparison")
	options.get_parent().visible=options.visible
	projections[1].visible=view.part.has("comparison")
	projections[0].text=view.mm(view.part.motion.tool.projection)+" mm"
	if projections[1].visible:
		projections[1].text=view.mm(view.part.comparison.tool.projection)+" mm"
	choose(0)
	rows.grab_focus()
	if view.part.has("plan"):
		var p:Dictionary=view.part.plan
		view.status(("Bundled result" if view.part.get("cached_plan",false) else "Local calculation")+"   ·   T%d   ·   %s   ·   %d of %d layers checked   ·   %s mm per layer   ·   Straight plunges assumed."%[p.number,view.part.plan_source,p.verified_layers,p.layers,view.mm(p.step)],app.DIM)
	else:
		view.status("Find tools compares Fusion cutters on this path. Press L for tools or D for detail.",app.DIM)

func frame_job(extra:Array):
	for child in layer.get_children():
		if child!=tool and child!=billet:
			child.free()
	scene.display(view.part,framing(extra))
	scene.highlight([],view.part.bounds,"")
	# View the near side of the clamp from positive CAD Y.
	scene.yaw=2.62
	scene.elevation=0.52
	if view.part.has("demo"):
		scene.zoom=0.82
		scene.focus=scene.local_point([0,0,33])
	scene.update_view()
	var stock:Array=view.part.motion.stock
	var low:Vector3=scene.local_point(stock)
	var high:Vector3=scene.local_point(stock.slice(3))
	scene.shadow.visible=true
	scene.shadow.position=Vector3((low.x+high.x)*0.5,low.y-0.025,(low.z+high.z)*0.5)
	scene.shadow.scale=Vector3(absf(high.x-low.x)+0.27,1,absf(high.z-low.z)+0.24)
	var hit:Variant=view.part.motion.moves.back().hit
	show_stock=hit==null or hit.obstacle!="Part"
	for fixture in view.part.motion.fixtures:
		var a:Vector3=scene.point(fixture.bounds)
		var b:Vector3=scene.point(fixture.bounds,3)
		var block:=BoxMesh.new()
		block.size=(b-a).abs()/scene.diagonal
		instance(layer,block,Color("e4a43e")).position=((a+b)*0.5-scene.origin)/scene.diagonal

func instance(parent:Node,mesh:Mesh,color:Color) -> MeshInstance3D:
	var node:=MeshInstance3D.new()
	node.mesh=mesh
	var material:=StandardMaterial3D.new()
	material.albedo_color=color
	material.roughness=0.54
	node.material_override=material
	parent.add_child(node)
	return node

func choose(choice:int):
	for i in 2:
		app.segment(projections[i],choice==i)
	show_report(view.part.motion if choice==0 else view.part.comparison,true)

func show_report(next_report:Dictionary,match_tip:bool):
	pause()
	var previous:float=-1.0
	if match_tip and not report.is_empty():
		var old:Variant=report.moves[index].hit
		previous=progress*(old.fraction if old!=null else 1.0)
	empty(tool)
	sections.clear()
	state=-1
	report=next_report
	slider.set_block_signals(true)
	slider.max_value=report.count*1000
	slider.set_block_signals(false)
	scene.track=[]
	if view.part.has("plan"):
		for segment in report.moves:
			var endpoint:Array=segment.end if segment.hit==null else segment.hit.tip
			scene.track.append([scene.local_point(segment.start),scene.local_point(endpoint),segment.mode=="travel"])
	var t:Dictionary=report.tool
	dimensions.text="Ø%s cutter   ·   Ø%s shank   ·   Ø%s holder\nTip to holder"%[view.mm(t.diameter),view.mm(t.shank_diameter),view.mm(t.holder_diameter)]
	if not view.part.has("comparison"):
		dimensions.text+="   "+view.mm(t.projection)+" mm"
	for key in report.sections:
		var section:Array=report.sections[key]
		var cylinder:=CylinderMesh.new()
		cylinder.height=section[2]/scene.diagonal
		cylinder.top_radius=section[1]/scene.diagonal
		cylinder.bottom_radius=cylinder.top_radius
		cylinder.radial_segments=96
		var node:=instance(tool,cylinder,normal_color(key))
		node.position.y=(section[0]+section[2]*0.5)/scene.diagonal
		sections[key]=node
	rows.reset()
	for i in report.moves.size():
		var move:Dictionary=report.moves[i]
		var label:String=move.mode.capitalize()
		if view.part.has("plan"):
			label="Retract" if move.mode=="travel" else ("Plunge" if i%2==0 else "Pass %d"%((i+1)/2))
		var outcome:="Completed"
		if move.hit!=null:
			outcome="Stopped at %.1f%%"%(move.hit.fraction*100)
		elif move.removed>0:
			outcome="−%s mm³"%view.mm(move.removed)
		rows.append(["%02d"%(i+1),label,outcome],app.ALERT if move.hit!=null else app.DIM)
	var hit:Variant=report.moves.back().hit
	job_bar.visible=view.part.has("plan") and not choices.visible
	if job_bar.visible:
		var p:Dictionary=view.part.plan
		plan_info.text="Leave %s mm per wall\nLeave %s mm on floor"%[view.mm(p.wall),view.mm(p.floor)]
		copy_job.visible=hit==null
	if not match_tip:
		show_stock=hit==null or hit.obstacle!="Part"
	summary.add_theme_color_override("font_color",app.INK if hit==null else app.ALERT)
	if hit!=null:
		summary.text=hit.component+" touches "+hit.obstacle
		var reason:="Contact at the start." if hit.fraction==0 else ("Contact at the endpoint." if hit.pair_at_end else "Both endpoints miss this contact.")
		explanation.text="%s Move %d of %d stopped. Later motion unchecked."%[reason,report.moves.size(),report.count]
	else:
		summary.text="No conflict detected"
		explanation.text="All %d moves checked with the modeled geometry. Clearance margins unverified."%report.count
		if job_bar.visible:
			summary.text="Roughing pass complete"
			explanation.text="%d layers   ·   %s mm³ left in slot\nNo modeled conflict detected."%[view.part.plan.layers,view.mm(view.part.plan.remaining)]
	if previous<0 or index>=report.moves.size():
		select(report.moves.size()-1)
	else:
		# Compare projections at the same tip position, clamped to the
		# first conflict when the new run stops sooner.
		var next:Variant=report.moves[index].hit
		var limit:float=next.fraction if next!=null else 1.0
		jump(index,minf(1.0,previous/limit) if limit>0 else 1.0)

func normal_color(key:String) -> Color:
	return Color({"Flutes":"139e89","Shank":"8091a3","Holder":"34485e"}[key])

func toggle_stock():
	show_stock=not show_stock
	seek(progress)

func stock_at(id:int):
	scene.body.visible=not show_stock
	scene.lines.visible=not show_stock
	billet.visible=show_stock
	stock_button.text="Show part" if show_stock else "Show stock"
	if id==state:
		return
	state=id
	empty(billet)
	for solid in report.states[id]:
		var builder:=SurfaceTool.new()
		builder.begin(Mesh.PRIMITIVE_TRIANGLES)
		builder.set_smooth_group(-1)
		builder.set_color(Color("d0cfd2"))
		for i in range(0,solid.triangles.size(),3):
			for j in [0,2,1]:
				var offset:=int(solid.triangles[i+j])*3
				builder.add_vertex((scene.point(solid.vertices,offset)-scene.origin)/scene.diagonal)
		builder.generate_normals()
		instance(billet,builder.commit(),Color.WHITE).material_override=scene.metal

func select(i:int):
	pause()
	jump(i,1.0)

func jump(i:int,fraction:float):
	index=i
	rows.focus_row(i)
	var move:Dictionary=report.moves[i]
	scene.trajectory=[scene.local_point(move.start),scene.local_point(move.end if move.hit==null else move.hit.tip)]
	seek(fraction)

func seek(fraction:float):
	progress=fraction
	var move:Dictionary=report.moves[index]
	var impact:bool=move.hit!=null and (progress>=1 or move.hit.fraction==0)
	var ratio:float=progress*(move.hit.fraction if move.hit!=null else 1.0)
	slider.set_value_no_signal((index+ratio)*1000)
	slider.queue_redraw()
	counter.text="Move %d of %d"%[index+1,report.count]
	var tip:=[]
	for k in 3:
		tip.append(lerpf(move.start[k],move.end[k],ratio))
	tool.position=scene.local_point(tip)
	var completed:=index+int(progress>=1 and not impact)
	var last:Dictionary=report.moves[completed-1] if completed else {}
	stock_at(int(last.state) if completed else 0)
	pose.text="Move %d   ·   %.1f%%\nTip XYZ    %s mm"%[index+1,ratio*100,view.dims(tip,"   ")]
	removal.text="After %d completed   ·   %s mm³ removed"%[completed,view.mm(last.total_removed if completed else 0)]
	for key in sections:
		sections[key].material_override.albedo_color=Color("d74228") if impact and move.hit.component==key else normal_color(key)
	scene.contact=impact
	scene.target=tool.position
	scene.caption=""
	if impact:
		var contact:Array=move.hit.witness if move.hit.witness!=null else tip
		scene.target=scene.local_point(contact)
		scene.caption=move.hit.component+(" contact" if move.hit.witness!=null else " conflict · tip")
	play.icon=view.Icons.get_icon("pause" if playing else "play")
	play.text="Pause" if playing else ("Replay" if at_end() else "Play")
	scene.update_view()

func at_end() -> bool:
	return index==report.moves.size()-1 and progress>=1

func pause():
	playing=false
	set_process(false)
	if not report.is_empty():
		play.icon=view.Icons.get_icon("play")
		play.text="Replay" if at_end() else "Play"

func toggle_play():
	if playing:
		pause()
		return
	playing=true
	if at_end():
		jump(0,0)
	play.icon=view.Icons.get_icon("pause" if playing else "play")
	play.text="Pause"
	set_process(true)

func _process(delta:float):
	if progress>=1:
		if at_end():
			pause()
			return
		jump(index+1,0)
	var move:Dictionary=report.moves[index]
	var end:Array=move.hit.tip if move.hit!=null else move.end
	var distance:float=scene.point(move.start).distance_to(scene.point(end))
	seek(minf(1,progress+delta/clampf(distance/40.0,0.5,5)))
