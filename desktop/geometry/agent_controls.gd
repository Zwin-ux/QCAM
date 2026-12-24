extends RefCounted
## Share one valid slot setup. All changes go through the existing planner.
const Tools=preload("res://tools.gd")
var view
var planner
var initial:Dictionary
var draft:Dictionary
var rows:Dictionary
var allow_box:bool
var revision:=1
var slot:int
var feature:Dictionary
var library:Array
var result:Dictionary={}

func snapshot() -> Dictionary:
	var fields:={}
	for k in planner.edits:
		fields[k]=planner.edits[k].text
	return {"row":planner.rows.current,"fields":fields,"fixture":planner.fixture.text}

func begin(parent,edit_box:bool) -> String:
	view=parent
	planner=view.planner
	if not planner.visible or view.reader.pid>0 or planner.request().has("error"):
		return "Choose an eligible tool and valid slot setup first."
	slot=planner.slot
	feature=planner.feature
	library=planner.tools
	allow_box=edit_box
	initial=snapshot()
	draft=initial.duplicate(true)
	rows={}
	for i in library.size():
		var t:Dictionary=library[i]
		var why:String=planner.issue(t,planner.edits.holder_diameter.text.to_float(),planner.edits.holder_length.text.to_float())
		if why.is_empty() and rows.size()<24:
			rows[int(t.tool_number)]=i
	if not initial.row in rows.values():
		return "Use a smaller library containing your selected tool. Up to 24 eligible tools can be shared."
	return ""

func in_scope() -> bool:
	if not view.is_visible_in_tree() or view.reference.visible or view.cutters.rejected:
		return false
	if slot>=view.part.features.size() or not is_same(view.part.features[slot],feature) or not is_same(library,view.cutters.tools):
		return false
	if planner.visible:
		return planner.slot==slot and snapshot()==draft
	return view.motion.visible and view.part.has("plan") and view.part.plan.slot==slot and not view.motion.choices.visible and not result.is_empty()

func inspect() -> Dictionary:
	var choices:=[]
	for number in rows:
		var tool:Dictionary=library[rows[number]]
		choices.append({"number":number,"diameter":tool.d,"flute":tool.flute,"reach":tool.plan})
	var request:Dictionary=planner.request()
	if request.has("error"):
		return {"error":"The setup needs review in QCAM."}
	var boxes:=[]
	for box in request.fixtures:
		boxes.append(box.bounds)
	return {"revision":revision,"units":"mm","scope":"Slot roughing simulation only. No machining approval.",
		"slot":{"length":feature.length,"width":feature.width,"depth":feature.depth,"ends_xy":feature.ends_xy},
		"tools":choices,"selected":request.tool.number,"settings":request.settings,"stock":request.stock,
		"fixture_bounds":boxes,"may_edit_extra_box":allow_box,"result":result if not result.is_empty() else null}

func apply_draft(state:Dictionary):
	planner.rows.focus_row(state.row)
	for k in state.fields:
		planner.edits[k].text=state.fields[k]
	planner.fixture.text=state.fixture
	planner.refresh()

func preview(args:Dictionary,reset:bool) -> Dictionary:
	var next:Dictionary=(initial if reset else draft).duplicate(true)
	if not reset and args.size()==1:
		return {"error":"Supply a tool number, stepdown or allowed extra box."}
	if args.has("tool_number"):
		var number:Variant=args.tool_number
		if not Tools.number(number) or number<1 or number>99999 or number!=floor(number) or not rows.has(int(number)):
			return {"error":"Choose a shared eligible tool number."}
		next.row=rows[int(number)]
	if args.has("stepdown"):
		var step:Variant=args.stepdown
		if not Tools.number(step) or step<0.01 or step>2000:
			return {"error":"Invalid stepdown."}
		next.fields.stepdown=String.num(step,6)
	if args.has("extra_box"):
		var box:Variant=args.extra_box
		if not allow_box or not box is Array or box.size()!=6:
			return {"error":"Box editing requires permission and six coordinates."}
		for value in box:
			if not Tools.number(value) or absf(value)>100000:
				return {"error":"Invalid fixture coordinate."}
		next.fixture=planner.preview.coordinates(box)
		if next.fixture.length()>planner.fixture.max_length:
			return {"error":"Reduce coordinate precision."}
	# Check a proposed setup before leaving an existing simulation. The hidden
	# planner still holds the inputs used to produce that result.
	var checked:Dictionary=planner.request(next)
	if checked.has("error"):
		return {"error":checked.error}
	if view.motion.visible:
		view.motion.edit_setup()
	apply_draft(next)
	draft=next
	result={}
	revision+=1
	return inspect()

func finish() -> Dictionary:
	if not view.motion.visible or not view.part.has("plan") or view.part.get("cached_plan",false):
		return {"error":"No new result. Check the setup and reader in QCAM."}
	var report:Dictionary=view.motion.report
	var last:Dictionary=report.moves.back()
	result={"state":"contact" if last.hit!=null else "completed","tool":view.part.plan.number,
		"moves":report.count,"completed_moves":report.moves.size()-int(last.hit!=null),
		"checked_layers":view.part.plan.verified_layers,"source":"local geometry engine"}
	if last.hit!=null:
		result.contact={"move":report.moves.size(),"fraction":last.hit.fraction,
			"component":last.hit.component,"witness_mm":last.hit.witness,
			"obstacle":last.hit.obstacle if last.hit.obstacle in ["Part","Stock"] else "Fixture"}
		result.unchecked_remainder=true
	revision+=1
	return inspect()

func execute(name:String,args:Dictionary) -> Dictionary:
	if not in_scope() or view.reader.pid>0:
		return {"error":"Session changed or geometry worker is busy."}
	if name=="qcam_inspect" and args.is_empty():
		return inspect()
	if not Tools.number(args.get("revision")) or args.revision!=revision:
		return {"error":"Stale revision. Inspect the current setup before acting."}
	for key in args:
		if key!="revision" and (name!="qcam_preview" or key not in ["tool_number","stepdown","extra_box"]):
			return {"error":"Unsupported parameter."}
	match name:
		"qcam_preview","qcam_reset":
			return preview(args,name=="qcam_reset")
		"qcam_simulate":
			if not planner.visible:
				return {"error":"Preview a setup before running another simulation."}
			planner.run(true)
			return {"pending":true} if view.reader.pid>0 else finish()
		"qcam_replay":
			if result.is_empty() or not view.motion.visible:
				return {"error":"Simulate a setup first."}
			view.motion.pause()
			view.motion.jump(0,0)
			view.motion.toggle_play()
			return {"revision":revision,"playing":"checked motion only"}
	return {"error":"Unsupported operation."}
