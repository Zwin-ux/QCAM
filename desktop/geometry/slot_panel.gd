extends VBoxContainer
## The UI selects inputs. The worker re-derives the track from the STEP bytes.
const Choices=preload("res://geometry/motion_choices.gd")
const Screen=preload("res://geometry/cutter_screen.gd")
var view
var app
var feature:Dictionary
var slot:=-1
var rows:=preload("res://geometry/check_table.gd").new()
var tools:=[]
var edits:={}
var holder:Label
var setup:Label
var guide:Label
var fixture:LineEdit
var box_button:Button
var preview:=preload("res://geometry/fixture_preview.gd").new()
var generate:Button
var source:Label
var stock:Array
var fixtures:Array
var pending:={}
var defaults:={"stepdown":2.5,"floor":0.25,"lift":5.0,"holder_diameter":24.0,"holder_length":26.0}

func build(parent):
	view=parent
	app=view.app
	hide()
	add_theme_constant_override("separation",8)
	var bar:HBoxContainer=app.row(self)
	app.action(bar,"‹  Features",leave)
	app.gap(bar)
	var agent:Button=app.action(bar,"Agent…",view.canvas.agent.open)
	agent.tooltip_text="Connect Claude Code or Codex to this slot"
	app.text(bar,"Slot roughing",20)
	guide=app.text(self,"",15,app.DIM,true)
	source=app.text(self,"",15,app.INK)
	source.clip_text=true
	add_child(rows)
	rows.build(app)
	rows.custom_minimum_size.y=98
	rows.picked.connect(func(_i): view.suite.invalidate(); refresh())
	holder=app.text(self,"",14,app.DIM,true)
	var fields:VBoxContainer=app.column(app.frame(self,app.DEEP,12,9),4)
	var names:=["Max depth per layer","Leave on floor","Lift above stock","Holder diameter","Holder length"]
	for key in defaults:
		var row:HBoxContainer=app.row(fields,4)
		app.text(row,names[edits.size()],15)
		app.gap(row)
		var edit:LineEdit=app.editor(row)
		edit.alignment=HORIZONTAL_ALIGNMENT_RIGHT
		edit.custom_minimum_size.x=84
		edit.max_length=12
		edit.text_changed.connect(func(_v): view.suite.invalidate(); refresh())
		edit.text_submitted.connect(func(_v): edit.release_focus())
		app.text(row,"mm",14,app.DIM)
		edits[key]=edit
	setup=app.text(self,"",14,app.DIM,true)
	var fixture_bar:HBoxContainer=app.row(self)
	app.text(fixture_bar,"Extra fixture box (mm)",15)
	app.gap(fixture_bar)
	box_button=app.action(fixture_bar,"Add box",toggle_box)
	preview.build(self)
	visibility_changed.connect(func():
		if not visible: preview.reset())
	fixture=app.editor(self)
	fixture.placeholder_text="xmin, ymin, zmin, xmax, ymax, zmax"
	fixture.max_length=144
	fixture.tooltip_text="Minimum X, Y, Z then maximum X, Y, Z. Drag the gold box in the XY plane."
	fixture.text_changed.connect(func(_v): view.suite.invalidate(); refresh())
	generate=app.action(self,"Generate and check",run,true)
	app.text(self,"Simulation only   ·   No machining approval",14,app.DIM)
	view.reader.planned.connect(complete)

func available() -> bool:
	if view.surfaces or view.selected<0 or not view.part.has("step_source") or not view.part.has("step_id") or view.selected>=view.part.features.size():
		return false
	var f:Dictionary=view.part.features[view.selected]
	return f.kind=="Slot" and f.has("ends_xy") and f.access.size()==1 and f.access[0].status=="at_bounds"

func open():
	view.suite.review.leave()
	if view.reader.pid>0 or not available():
		return
	if not view.measurements.toggled.is_empty():
		view.select(view.selected)
	var cutters=view.cutters
	var preferred:=-1
	var from_comparison:bool=cutters.visible
	if cutters.visible and cutters.current>=0:
		preferred=int(cutters.result.rows[cutters.current].index)
	cutters.leave()
	slot=view.selected
	feature=view.part.features[slot]
	stock=view.part.get("stock_box",view.part.bounds)
	fixtures=view.part.get("fixture_boxes",[])
	var saved:Dictionary=view.part.get("slot_inputs",{})
	for key in edits:
		edits[key].text=view.mm(saved.get(key,defaults[key]))
	fixture.text=view.part.get("slot_fixture","")
	setup.text="Stock %s mm   ·   %d fixtures\n%s"%[view.dims([stock[3]-stock[0],stock[4]-stock[1],stock[5]-stock[2]]),fixtures.size(),"From motion setup" if view.part.has("stock_box") else "Assumed full box at the part bounds"]
	guide.text="%s × %s mm   ·   %s mm deep\nOne centre pass per layer, alternating ends."%[view.mm(feature.length),view.mm(feature.width),view.mm(feature.depth)]
	source.text=cutters.source
	source.tooltip_text=cutters.source
	tools=cutters.tools
	rows.reset()
	var best:=-1
	for i in tools.size():
		var t:Dictionary=tools[i]
		var why:=issue(t,2001)
		rows.append([t.identity,"Ø"+view.mm(t.d),"Review" if why else view.mm(t.plan)+" mm reach"],app.GOLD if why else app.DIM,why if why else t.part)
		if not why and best<0:
			best=i
		if preferred<0 and t.tool_number==view.part.get("slot_tool",-1):
			preferred=i
	if not tools.is_empty():
		rows.focus_row(preferred if preferred>=0 else maxi(0,best))
	view.suite.restore_draft(not from_comparison)
	view.inspector.hide()
	view.canvas.sync()
	show()
	refresh()
	rows.grab_focus()
	view.status("Drag the gold box in XY or edit its corners. Changed setups need the local STEP reader. Check all assumed dimensions.",app.DIM)

func issue(t:Dictionary,diameter:float,length:=0.0) -> String:
	var base:={"diameter":t.d,"holder_diameter":diameter}
	if length>0:
		base.holder_length=length
	var why:=Choices.reason(t,base)
	if why:
		return why
	if feature.width-t.d<0.1-Screen.EPS:
		return "Leave at least 0.05 mm per wall."
	var result:=Screen.evaluate(t,Screen.requirements(view.part,feature))
	return "" if result.state==Screen.MATCH else result.issue

func toggle_box():
	view.suite.invalidate()
	if view.reader.pid>0:
		return
	if fixture.text.strip_edges().is_empty():
		# Start beside the slot, with the base on top of the stock.
		var x:float=feature.center[0]
		var y:float=feature.center[1]
		var z:float=stock[5]
		var ends:Array=feature.ends_xy
		var offset:float=feature.width*0.5+3.5
		if absf(ends[0][1]-ends[1][1])>=absf(ends[0][0]-ends[1][0]):
			x+=offset if x>(stock[0]+stock[3])*0.5 else -offset
		else:
			y+=offset if y>(stock[1]+stock[4])*0.5 else -offset
		fixture.text=preview.coordinates([x-1.5,y-1,z,x+1.5,y+1,z+16])
	else:
		fixture.clear()
	refresh()

func request(proposal:Dictionary={}) -> Dictionary:
	if view.cutters.rejected:
		return {"error":"Import failed. Choose a library again in Compare cutters."}
	var row:int=proposal.get("row",rows.current)
	if row<0 or row>=tools.size():
		return {"error":"Select a numbered flat end mill."}
	var t:Dictionary=tools[row]
	var settings:={}
	for key in edits:
		var text:String=edits[key].text.strip_edges() if proposal.is_empty() else proposal.fields[key].strip_edges()
		var value:=text.to_float()
		if not text.is_valid_float() or not is_finite(value) or value<0.01 or value>2000:
			return {"error":"Enter dimensions from 0.01 to 2,000 mm."}
		settings[key]=value
	var why:=issue(t,settings.holder_diameter,settings.holder_length)
	if why:
		return {"error":why}
	if settings.floor<0.05 or settings.floor>feature.depth-0.01:
		return {"error":"Leave at least 0.05 mm on the floor and room to cut."}
	var depth:float=stock[5]-feature.center[2]+feature.depth-settings.floor
	if t.flute<depth-Screen.EPS:
		return {"error":"Flute too short for this stock height."}
	if ceil(depth/settings.stepdown-1e-10)>15:
		return {"error":"Choose a larger stepdown for up to 15 layers."}
	var boxes:=fixtures.duplicate()
	var corners:String=proposal.get("fixture",fixture.text)
	if not corners.strip_edges().is_empty():
		var b:=[]
		for item in corners.split(","):
			var text:String=item.strip_edges()
			if not text.is_valid_float() or not is_finite(text.to_float()) or absf(text.to_float())>100000:
				return {"error":"Use six numbers within ±100,000 mm."}
			b.append(text.to_float())
		if b.size()!=6:
			return {"error":"Enter two XYZ corners, separated by commas."}
		var overlaps:=true
		for i in 3:
			if b[i+3]-b[i]<0.01:
				return {"error":"Box spans must be at least 0.01 mm."}
			if b[i+3]<=stock[i] or b[i]>=stock[i+3]:
				overlaps=false
		if overlaps:
			return {"error":"Fixture overlaps the stock. Check the corners."}
		if boxes.size()>=12:
			return {"error":"The setup already contains 12 fixtures."}
		boxes.append({"name":"Extra fixture","bounds":b})
	return {"slot":slot,"step_id":view.part.step_id,"stock":stock,"fixtures":boxes,"settings":settings,
		"tool":{"number":t.tool_number,"diameter":t.d,"flute":t.flute,"projection":t.plan,"overall":t.overall}}

func refresh():
	if not visible:
		return
	var r:=request()
	box_button.text="Add box" if fixture.text.strip_edges().is_empty() else "Remove"
	preview.update_boxes(r.get("fixtures",fixtures))
	generate.disabled=r.has("error") or view.reader.pid>0
	if r.has("error"):
		holder.text=r.error
		holder.add_theme_color_override("font_color",app.ALERT)
		return
	holder.add_theme_color_override("font_color",app.DIM)
	var depth:float=stock[5]-feature.center[2]+feature.depth-r.settings.floor
	var layers:=ceili(depth/r.settings.stepdown-1e-10)
	holder.text="%s mm per wall   ·   %d layers   ·   %s mm flute"%[view.mm((feature.width-r.tool.diameter)/2),layers,view.mm(r.tool.flute)]

func leave():
	if view.reader.pid>0:
		return
	hide()
	view.inspector.show()
	view.canvas.sync()
	if view.canvas.detailed:
		view.items.grab_focus()
	view.status("Select a top slot to generate a roughing path.",app.DIM)

func run(recompute:=false):
	if not visible or view.reader.pid>0:
		return
	var r:=request()
	if r.has("error"):
		refresh()
		return
	pending=r
	var path:String=view.part.step_source
	if path==":sample:":
		var cache:Dictionary=view.part.get("slot_previews",{})
		var standard:={"number":23,"diameter":6.0,"flute":10.0,"projection":18.0,"overall":45.0}
		if not recompute and cache.has(str(slot)) and r.tool==standard and r.settings==defaults and r.fixtures.is_empty() and r.stock==view.part.bounds:
			complete(cache[str(slot)],true)
			return
		r.step=view.sample_step()
	view.busy(true)
	view.status("Generating the slot path and checking each move locally…",app.DIM)
	view.reader.start(path,r)

func busy(active:bool):
	if not active:
		pending={}
	box_button.disabled=active
	for edit in edits.values()+[fixture]:
		edit.editable=not active
	rows.mouse_filter=MOUSE_FILTER_IGNORE if active else MOUSE_FILTER_STOP
	rows.focus_mode=FOCUS_NONE if active else FOCUS_ALL
	refresh()

func complete(result:Dictionary,cached:=false):
	if not visible or pending.is_empty():
		return
	var data:Dictionary=view.part.duplicate()
	data.cached_plan=cached
	data.motion=result.motion
	data.motion_id=result.motion_id
	data.plan=result.plan
	data.slot_inputs=result.plan.settings
	data.slot_tool=result.plan.number
	data.slot_fixture=fixture.text
	data.plan_source=source.text
	view.display(data,result.motion.part+"   ·   Slot roughing")
