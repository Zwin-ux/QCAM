extends VBoxContainer
## A reference never replaces the solid or supplies verified machining data.
var view
var title:Label
var summary:Label
var body:=TextEdit.new()
var mesh:=preload("res://geometry/solid_view.gd").new()
var drawing:=Control.new()
var apply_button:Button
var back:Button
var fit:Button
var open_button:Button
var impact:=preload("res://geometry/impact_panel.gd").new()
var reading:HBoxContainer
var report:=ScrollContainer.new()
var report_rows:VBoxContainer
var source_button:Button
var lines:=PackedVector2Array()
var bounds:=Rect2()
var library:={}
var prior_message:=""
var prior_color:=Color.WHITE

func build(parent):
	view=parent
	var app=view.app
	hide()
	size_flags_vertical=SIZE_EXPAND_FILL
	add_theme_constant_override("separation",1)
	var bar:HBoxContainer=app.row(app.frame(self,app.PANEL,20,12),14)
	back=app.action(bar,"‹   Back to part",leave)
	title=app.text(bar,"",17,app.INK)
	title.size_flags_horizontal=SIZE_EXPAND_FILL
	title.clip_text=true
	fit=app.action(bar,"Fit",mesh.fit)
	apply_button=app.action(bar,"Use library",use_library,true)
	source_button=app.action(bar,"Source",toggle_source)
	open_button=app.action(bar,"Open file…",view.choose)
	summary=app.text(app.frame(self,app.PANEL,22,12),"",18,app.INK,true)
	add_child(mesh)
	drawing.size_flags_vertical=SIZE_EXPAND_FILL
	drawing.resized.connect(drawing.queue_redraw)
	drawing.draw.connect(draw_plan)
	add_child(drawing)
	body.size_flags_vertical=SIZE_EXPAND_FILL
	body.editable=false
	body.wrap_mode=TextEdit.LINE_WRAPPING_BOUNDARY
	body.add_theme_font_size_override("font_size",16)
	body.add_theme_color_override("font_readonly_color",app.INK)
	body.add_theme_stylebox_override("read_only",app.skin(app.PANEL,0,22,16))
	reading=app.row(self,1)
	reading.size_flags_vertical=SIZE_EXPAND_FILL
	body.size_flags_horizontal=SIZE_EXPAND_FILL
	reading.add_child(body)
	reading.add_child(report)
	report.size_flags_horizontal=SIZE_EXPAND_FILL
	report.horizontal_scroll_mode=ScrollContainer.SCROLL_MODE_DISABLED
	report.follow_focus=true
	var page:PanelContainer=app.frame(report,app.PANEL,30,20)
	page.size_flags_horizontal=SIZE_EXPAND_FILL
	page.size_flags_vertical=SIZE_EXPAND_FILL
	report_rows=app.column(page,14)
	reading.add_child(impact)
	impact.build(self)

func present(data:Dictionary,filename:String):
	if view.home.visible:
		view.home.finish()
		prior_message=view.message.text
		prior_color=view.app.DIM
	back.text="‹   Home" if view.part.is_empty() else "‹   Back to part"
	view.busy(false)
	view.header_panel.hide()
	view.columns.hide()
	show()
	title.text=filename
	title.tooltip_text=filename
	summary.text=data.kind+"    "+data.summary
	mesh.visible=data.has("mesh")
	fit.visible=mesh.visible
	drawing.visible=data.has("lines")
	body.visible=not mesh.visible and not drawing.visible
	reading.visible=body.visible
	body.text=data.body
	body.scroll_vertical=0
	if mesh.visible:
		mesh.display(data.mesh)
		mesh.highlight([],data.mesh.bounds,"")
	elif drawing.visible:
		var xy:Array=data.lines
		bounds=Rect2(Vector2(xy[0],-xy[1]),Vector2.ZERO)
		for i in range(0,xy.size(),2):
			var p:=Vector2(xy[i],-xy[i+1])
			lines.append(p)
			bounds=bounds.expand(p)
		drawing.queue_redraw()
	library=data.get("library",{})
	apply_button.visible=not library.is_empty() and (view.motion.visible or (not view.surfaces and view.selected>=0))
	apply_button.text="Compare on path" if view.motion.visible else "Compare cutters"
	apply_button.tooltip_text="Use the reviewed library on "+view.title.text+" only. The files are not automatically linked."
	view.status(data.scope,view.app.DIM)
	impact.start(data)
	back.grab_focus()
	if view.practice_file and view.reader.reference_path==view.practice_file.get_path_absolute() and impact.practice:
		title.text="Repeat job     Practice"
		title.tooltip_text="Practice export"
		impact.fill_example()
		impact.check_change()

func clear_report():
	report.hide()
	source_button.hide()
	for child in report_rows.get_children():
		report_rows.remove_child(child)
		child.queue_free()
	body.visible=reading.visible

func toggle_source():
	report.visible=not report.visible
	body.visible=not report.visible
	source_button.text="Source" if report.visible else "Result"

func present_report(data:Dictionary):
	clear_report()
	var app=view.app
	var changed:bool=data.state=="changed"
	var color:Color=app.ALERT if changed else app.GOLD
	var count:int=data.affected.size()
	var headline:String="Recheck %d operation%s"%[count,"" if count==1 else "s"] if changed else data.body.get_slice("\n",0)
	app.text(report_rows,headline,26,app.INK,true)
	var facts:Dictionary=data.inputs
	app.text(report_rows,"Job %s    Rev %s    Assembly %s    Holder %s"%[facts.job,facts.revision,facts.assembly,facts.holder],15,app.DIM,true)
	var chart:=preload("res://geometry/projection.gd").new()
	chart.custom_minimum_size.y=228
	chart.result=data
	report_rows.add_child(chart)
	var delta:String="Difference unknown" if data.delta_mm==null else "Difference   "+data.delta_mm+" mm"
	app.text(report_rows,delta+"       Shop limit   ±"+facts.limit+" mm",17,color,true)
	app.text(report_rows,data.reason+"  Diagram shows projection only.",15,app.DIM,true)
	if data.unlinked:
		app.text(report_rows,"Missing links. The operation list may be incomplete.",16,app.ALERT,true)
	var labels:={"linked":"Recheck" if changed else "Linked","suppressed":"Suppressed","other":"Other row","unlinked":"Unresolved"}
	var shown:=0
	for group in labels:
		for op in data.operations:
			if shown>=40:
				break
			if op.group!=group:
				continue
			shown+=1
			var divider:=ColorRect.new()
			divider.color=app.LINE
			divider.custom_minimum_size.y=1
			report_rows.add_child(divider)
			var line:HBoxContainer=app.row(report_rows)
			app.text(line,"Setup %d     Op %d"%[op.setup,op.id],16)
			app.gap(line)
			app.text(line,op.state,15,app.DIM)
			var tag:Label=app.text(line,labels[group],15,app.ALERT if group=="linked" and changed else app.DIM)
			tag.custom_minimum_size.x=104
			tag.horizontal_alignment=HORIZONTAL_ALIGNMENT_RIGHT
	if data.operations.size()>shown:
		app.text(report_rows,"First 40 shown. Open Source for the complete list.",15,app.GOLD,true)
	app.text(report_rows,"Motion unchecked. Review the setup and paths in CAM.",14,app.DIM,true)
	source_button.show()
	toggle_source()
	report.scroll_vertical=0

func draw_plan():
	if lines.is_empty() or minf(drawing.size.x,drawing.size.y)<=60:
		return
	var scale_factor:=minf((drawing.size.x-60)/maxf(bounds.size.x,0.00001),(drawing.size.y-60)/maxf(bounds.size.y,0.00001))
	var placed:=Transform2D(0,Vector2.ONE*scale_factor,0,drawing.size*0.5-bounds.get_center()*scale_factor)
	drawing.draw_multiline(placed*lines,view.app.GREEN,2,true)

func use_library():
	if not visible or library.is_empty():
		return
	var doc:=library
	var source:=title.text
	leave()
	if view.motion.visible:
		view.motion.choices.load_doc(doc,source)
	else:
		view.cutters.open()
		view.cutters.load_doc(doc,source,"file")

func leave():
	impact.reset()
	hide()
	library={}
	body.text=""
	lines.clear()
	mesh.body.mesh=null
	mesh.picker=null
	mesh.vertices.clear()
	mesh.indices.clear()
	mesh.normals.clear()
	view.header_panel.show()
	view.columns.show()
	view.status(prior_message,prior_color)
	if view.part.is_empty() and not view.home.visible:
		view.home.start()
		return
	if view.motion.visible:
		view.motion.rows.grab_focus()
	elif view.canvas.detailed:
		view.items.grab_focus()
	elif view.canvas.card.visible:
		view.canvas.action.grab_focus()
