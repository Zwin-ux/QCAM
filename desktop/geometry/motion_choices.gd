extends VBoxContainer
## Library filters run before the numeric request leaves the desktop parser.
const Pair = preload("res://geometry/tool_pair.gd")
const Tools = preload("res://tools.gd")
const Shop = preload("res://workshop.gd")
var motion
var view
var app
var picker:=FileDialog.new()
var details:=AcceptDialog.new()
var skip_text:=TextEdit.new()
var rows:=preload("res://geometry/check_table.gd").new()
var compare:Button
var save:Button
var handoff:=FileDialog.new()
var pair:=Vector2i(-1,-1)
var skipped_rows:=0
var origin:=""
var snapshot:=""
var batch_valid:=false
var library:Label
var verdict:Label
var omissions:Button
var sample:Button
var current:Button
var buttons:=[]
var results:=[]
var selected:=-1
var pending:={}
var source:=""
var source_path:=""

func build(parent):
	motion=parent
	app=parent.app
	view=parent.view
	hide()
	add_theme_constant_override("separation",5)
	var actions:HBoxContainer=app.row(self,2)
	buttons.append(app.action(actions,"Open library…",choose))
	current=app.action(actions,"Current",use_current)
	sample=app.action(actions,"Reset",use_sample)
	sample.tooltip_text="Restore the built-in tools for this example"
	buttons.append_array([current,sample])
	var head:HBoxContainer=app.row(self,4)
	library=app.text(head,"",14,app.DIM)
	library.clip_text=true
	library.size_flags_horizontal=SIZE_EXPAND_FILL
	omissions=app.action(head,"",func(): details.popup_centered(Vector2i(500,320)))
	verdict=app.text(self,"",15,app.INK,true)
	add_child(rows)
	rows.build(app,1)
	rows.custom_minimum_size.y=134
	var actions_pair:HBoxContainer=app.row(self,6)
	compare=app.action(actions_pair,"",swap,true)
	compare.size_flags_horizontal=SIZE_EXPAND_FILL
	compare.tooltip_text="Compare at the first contact position   ·   T"
	save=app.action(actions_pair,"Save pair…",choose_destination)
	save.tooltip_text="Save a local HTML comparison of these tools at first contact"
	buttons.append_array([compare,save])
	actions_pair.hide()
	add_child(handoff)
	handoff.title="Save tool comparison"
	handoff.access=FileDialog.ACCESS_FILESYSTEM
	handoff.use_native_dialog=true
	handoff.file_mode=FileDialog.FILE_MODE_SAVE_FILE
	handoff.filters=PackedStringArray(["*.html ; Offline comparison"])
	handoff.file_selected.connect(write_snapshot)
	handoff.canceled.connect(func(): snapshot="")
	rows.picked.connect(select)
	add_child(details)
	details.title="Library rows outside this check"
	details.add_child(skip_text)
	skip_text.editable=false
	skip_text.wrap_mode=TextEdit.LINE_WRAPPING_BOUNDARY
	add_child(picker)
	picker.access=FileDialog.ACCESS_FILESYSTEM
	picker.use_native_dialog=true
	picker.file_mode=FileDialog.FILE_MODE_OPEN_FILE
	picker.filters=PackedStringArray(["*.json,*.JSON ; Fusion tool library"])
	picker.file_selected.connect(import_json)
	view.reader.compared.connect(complete)

func clear_pair():
	batch_valid=false
	pair=Vector2i(-1,-1)
	snapshot=""
	compare.get_parent().hide()

func reset():
	clear_pair()
	hide()
	rows.reset()
	skip_text.text=""
	results=[]
	selected=-1
	pending={}
	source=""
	source_path=""

func prepare():
	var demo:bool=view.part.has("demo")
	source_path=":sample:" if demo else view.reader.source
	if view.part.has("plan"):
		source_path=view.part.step_source
	sample.visible=false
	current.visible=not view.cutters.tools.is_empty()
	current.tooltip_text="Use the feature inspector library • "+view.cutters.source
	if view.cutters.mode in ["sample","auto"]:
		current.text="Inspector"
	else:
		current.text="Current"
	library.text="No library selected"
	omissions.hide()
	verdict.text="Choose a tool library to compare this path."
	rows.hide()

func enter():
	if view.reader.pid>0:
		return
	motion.pause()
	show()
	motion.job_bar.hide()
	motion.options.hide()
	motion.options.get_parent().hide()
	motion.find_tools.text="Original"
	if not results.is_empty():
		select(selected)
		if not batch_valid:
			view.status("Previous comparison only. Select a library to recheck.",app.ALERT)
	elif view.part.has("demo") and source.is_empty():
		use_sample()
	else:
		view.status("Choose a library to compare against the current motion file. The job supplies the holder.",app.DIM)

func leave():
	snapshot=""
	if view.reader.pid>0:
		return
	hide()
	motion.options.visible=view.part.has("comparison")
	motion.options.get_parent().visible=motion.options.visible
	motion.find_tools.text="Find tools"
	motion.choose(0)
	view.status("Original assembly and path. Find tools reopens the comparison.",app.DIM)

func busy(active:bool):
	for b in buttons:
		b.disabled=active
	if not active:
		pending={}

func choose():
	if view.reader.pid<=0:
		picker.popup_centered_ratio(0.75)

func use_current():
	var c=view.cutters
	if c.rejected:
		reject("Library import failed. Choose a library again.")
		return
	start(c.tools,c.source,c.skipped,c.reasons)

func use_sample():
	if view.part.has("demo"):
		load_doc(view.part.demo.library,"Built-in tools",true)

func import_json(path:String):
	if view.reader.pid>0:
		return
	if not path.is_absolute_path() or path.get_extension().to_lower()!="json":
		reject("Choose a tool library exported from Fusion (.json).")
		return
	load_doc(Shop.read_json(path),path.get_file())

func reject(reason:String):
	clear_pair()
	view.status(reason+"  Previous view unchanged.",app.ALERT)

func load_doc(doc,title:String,cached:=false):
	if not doc is Dictionary or not doc.get("data") is Array or doc.data.is_empty() or doc.data.size()>5000:
		reject("Expected a tool library (.json) up to 16 MiB with 1–5,000 rows.")
		return
	var skips:={}
	var tools:=Tools.parse_library(doc,skips)
	start(tools,title,doc.data.size()-tools.size(),Tools.skip_summary(skips),cached)

static func reason(t:Dictionary,base:Dictionary) -> String:
	var n=t.get("tool_number")
	if not Tools.number(n) or n<=0 or n>=100000 or n!=floor(n):
		return "Missing valid tool number"
	if t.repeated:
		return "Duplicate tool number"
	if t.unverified and not t.get("confirmed",false):
		return "Missing radius or taper in source"
	if absf(t.d-base.diameter)>1e-8:
		return "Different diameter changes the cut"
	if t.d>=base.holder_diameter:
		return "Check the job holder diameter"
	if t.has("library_holder"):
		var h:Dictionary=t.library_holder
		if h.is_empty():
			return "Holder needs a known single cylinder"
		if base.has("holder_length") and (absf(h.diameter-base.holder_diameter)>0.00001 or absf(h.length-base.holder_length)>0.00001):
			return "Library holder differs   ·   Ø%s × %s mm"%[str(h.diameter),str(h.length)]
	if minf(t.d,t.flute)<0.01 or maxf(t.d,t.plan)>2000 or t.plan-t.flute<0.01:
		return "Unsupported dimensions or exposed shank"
	var value:String=t.get("measured_text","").strip_edges()
	if not value.is_empty() and (not value.is_valid_float() or not is_finite(value.to_float()) or absf(value.to_float()-t.plan)>1e-8):
		return "Reconcile measured projection with the library"
	return ""

func start(tools:Array,title:String,skipped:int,reasons:String,cached:=false):
	if view.reader.pid>0:
		return
	var numeric:=[]
	var labels:=[]
	var notes:=PackedStringArray()
	if skipped:
		notes.append(reasons if not reasons.is_empty() else "%d unsupported library rows"%skipped)
	for t in tools:
		var why:=reason(t,view.part.motion.tool)
		if not why.is_empty():
			skipped+=1
			notes.append(t.identity+"  ·  "+why)
			continue
		labels.append(t.identity)
		numeric.append({"number":t.tool_number,"diameter":t.d,"flute":t.flute,"projection":t.plan,"overall":t.overall})
	if numeric.size()>12:
		reject("%d matching rows. Export a subset of up to 12."%numeric.size())
		return
	motion.pause()
	clear_pair()
	pending={"cached":cached,"source":title,"labels":labels,"skipped":skipped,"notes":"\n".join(notes),"tools":numeric}
	if numeric.is_empty():
		complete({"order":[],"reports":[]})
		return
	if cached:
		complete(view.part.demo.choices)
		return
	view.busy(true)
	view.status("Comparing %d tools with the same path and holder. Previous result still shown."%numeric.size(),app.GREEN)
	var request:={"motion_id":view.part.motion_id,"tools":numeric}
	if view.part.has("plan"):
		request.job=view.part.plan.job
		if source_path==":sample:":
			request.step=view.sample_step()
	elif source_path==":sample:":
		request.job=view.part.demo.job
		request.step=view.part.demo.step
	view.reader.start(source_path,request)

static func valid_reports(data:Dictionary,batch:Dictionary) -> bool:
	if batch.is_empty() or not data.get("reports") is Array or not data.get("order") is Array:
		return false
	if data.reports.size()!=batch.labels.size() or data.order.size()!=batch.labels.size():
		return false
	var used:={}
	for i in data.order.size():
		var index:Variant=data.order[i]
		if not Tools.number(index) or index!=floor(index) or index<0 or index>=batch.tools.size() or used.has(int(index)):
			return false
		used[int(index)]=true
		var expected:Dictionary=batch.tools[int(index)]
		var actual:Dictionary=data.reports[i].tool
		for key in ["projection","flute","diameter"]:
			if not expected.has(key) or absf(actual[key]-expected[key])>0.000001:
				return false
	return true

func complete(data:Dictionary):
	var batch:=pending
	view.busy(false)
	if not valid_reports(data,batch):
		reject("Incomplete comparison.")
		return
	clear_pair()
	origin="Bundled simulation" if batch.get("cached",false) else "Local calculation"
	if view.part.has("demo"):
		origin+=" · synthetic job"
	skipped_rows=batch.skipped
	results=data.reports
	batch_valid=true
	source=batch.source
	sample.visible=view.part.has("demo") and not batch.get("cached",false)
	library.text=source
	library.tooltip_text=source
	skip_text.text=batch.notes
	omissions.text="%d skipped"%batch.skipped
	omissions.visible=batch.skipped>0
	selected=-1
	rows.reset()
	show()
	motion.options.hide()
	motion.options.get_parent().hide()
	motion.find_tools.text="Original"
	if results.is_empty():
		rows.hide()
		verdict.text="No eligible tools. Original job shown below."
		motion.show_report(view.part.motion,false)
		motion.dimensions.text="Original job   ·   Ø%s cutter   ·   %s mm reach"%[view.mm(motion.report.tool.diameter),view.mm(motion.report.tool.projection)]
		view.status("No candidate from "+source+". Select the skipped count to see why.",app.ALERT)
		return
	rows.show()
	var first:=""
	var candidate:=""
	for i in results.size():
		var j:=int(data.order[i])
		var label:String=batch.labels[j]
		var t:Dictionary=batch.tools[j]
		var hit:Variant=results[i].moves.back().hit
		if i==0:
			first="T%d"%t.number
		var completed:=Pair.finished(results[i])
		if selected<0 and completed:
			selected=i
			candidate="T%d"%t.number
		var outcome:String=hit.component+" hit" if hit!=null else ("Completed" if completed else "No stock cut")
		var tip:="%s   ·   %s mm flute   ·   %s mm overall"%[label,view.mm(t.flute),view.mm(t.overall)]
		rows.append(["T%d"%t.number,view.mm(t.projection)+" mm reach",outcome],app.ALERT if hit!=null else (app.GREEN if completed else app.GOLD),tip,t.number)
	verdict.text="Model picked "+first+"   ·   "+("Candidate "+candidate if selected>=0 else "No candidate") if candidate!=first else "Model ranked "+first+" first"
	selected=maxi(0,selected)
	motion.frame_job(results)
	select(selected)
	rows.grab_focus()
	verdict.tooltip_text="Ranked using synthetic cuts. The simulation checks each tool separately."
	view.status(origin+"   ·   Verify the holder and tool projection.",app.DIM)

func select(i:int):
	if view.reader.pid>0 or i<0 or i>=results.size():
		return
	selected=i
	rows.focus_row(i)
	motion.show_report(results[i],false)
	var t:Dictionary=motion.report.tool
	motion.dimensions.text="T%d   ·   Ø%s   ·   %s mm flute   ·   Ø%s × %s holder"%[rows.get_item_metadata(i),view.mm(t.diameter),view.mm(t.flute),view.mm(t.holder_diameter),view.mm(t.holder_length)]
	snapshot=""
	pair=Pair.find(results,i,pair.x) if batch_valid else Vector2i(-1,-1)
	compare.get_parent().visible=pair.x>=0
	if pair.x>=0:
		var target:=pair.y if selected==pair.x else pair.x
		var other:Dictionary=results[target].tool
		var delta:float=other.projection-t.projection
		var label:="at contact"
		if absf(delta)>0.00005 and absf(delta)<100 and other.flute==t.flute and other.shank_diameter==t.shank_diameter:
			label=("%s%s mm"%["+" if delta>0 else "−",view.mm(absf(delta))])
		compare.text="Compare T%d   ·   %s"%[rows.get_item_metadata(target),label]
		save.tooltip_text="Save T%d and T%d as offline HTML"%[rows.get_item_metadata(pair.x),rows.get_item_metadata(pair.y)]

func swap():
	if pair.x<0 or not visible or view.reader.pid>0:
		return
	var anchor:Dictionary=results[pair.x]
	var position:int=anchor.moves.size()-1
	var next:=pair.y if selected==pair.x else pair.x
	var fraction:float=anchor.moves.back().hit.fraction if next==pair.y else 1.0
	var stock:bool=motion.show_stock
	select(next)
	if stock!=motion.show_stock:
		motion.toggle_stock()
	motion.jump(position,fraction)

func render_pair() -> String:
	if pair.x<0 or not visible or view.reader.pid>0:
		return ""
	var ids:=Vector2i(rows.get_item_metadata(pair.x),rows.get_item_metadata(pair.y))
	return Pair.html(view,results[pair.x],results[pair.y],ids,source,origin,skipped_rows,rows.get_item_metadata(0))

func choose_destination():
	snapshot=render_pair()
	if not snapshot.is_empty():
		handoff.current_file="QCAM-T%d-T%d.html"%[rows.get_item_metadata(pair.x),rows.get_item_metadata(pair.y)]
		handoff.popup_centered_ratio(0.65)

func write_snapshot(path:String):
	var content:=snapshot
	snapshot=""
	if content.is_empty() or pair.x<0 or not visible or view.reader.pid>0:
		view.status("Comparison changed. Choose Save pair again.",app.ALERT)
		return
	if not path.is_absolute_path() or path.get_extension().to_lower()!="html" or FileAccess.file_exists(path):
		view.status("Choose a new .html filename. Existing files are preserved.",app.ALERT)
		return
	var file:=FileAccess.open(path,FileAccess.WRITE)
	if file:
		file.store_string(content)
		file.flush()
		var ok:=file.get_error()==OK
		file.close()
		if ok:
			view.status("Saved "+path.get_file()+" locally. Check job and library names before sharing.",app.DIM)
			return
	view.status("Could not save comparison. Choose a writable folder.",app.ALERT)
