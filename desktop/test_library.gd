extends SceneTree

# Optional offline compatibility check. Only aggregates are written to stdout.
const Screen = preload("res://geometry/cutter_screen.gd")
const Reader = preload("res://geometry/step_import.gd")
const Shop = preload("res://workshop.gd")
const Tools = preload("res://tools.gd")
const Enclosure = preload("res://enclosure.gd")

func _initialize():
	var args:=OS.get_cmdline_user_args()
	if args.size() not in [1,2]:
		printerr("After -- supply one Fusion JSON path and optionally an absolute STEP path")
		quit(2)
		return
	var raw=Shop.read_json(args[0])
	if not raw is Dictionary or not raw.get("data") is Array or raw.data.size()>5000:
		printerr("Invalid or oversized file")
		quit(2)
		return
	var skips:={}
	var tools:=Tools.parse_library(raw,skips)
	var review:=Enclosure.inspect(tools)
	var fixture:=Tools.shortlist(tools,{"depth":18,"plan_jaw":null,"jaw":null,"margin":null})
	var counts:={"rows":raw.data.size(),"flat_end_mills":0,"reviewable":tools.size(),
		"missing_tip_or_taper":0,"duplicate_number":0,"enclosure_nominal":review.candidates,
		"enclosure_unresolved":review.unresolved,"fixture_candidates":fixture.candidates}
	for item in raw.data:
		if item is Dictionary and item.get("type")=="flat end mill":
			counts.flat_end_mills+=1
	for tool in tools:
		if tool.unverified:
			counts.missing_tip_or_taper+=1
		if tool.repeated:
			counts.duplicate_number+=1
	counts.omitted=skips
	print(JSON.stringify(counts))
	var saved:=Tools.parse_library({"data":Shop.inventory(raw)})
	if saved.size()!=tools.size() or review.best!=-1 or fixture.best!=-1:
		quit(1)
		return
	for i in range(tools.size()):
		for key in ["unverified","repeated","flute","d","plan","overall","name"]:
			if tools[i][key]!=saved[i][key]:
				printerr("Projection mismatch")
				quit(1)
				return
	if args.size()==1:
		quit(0)
		return
	call_deferred("check_part",args[1],tools)

func check_part(path:String,tools:Array):
	var reader:=Reader.new()
	root.add_child(reader)
	reader.failed.connect(func(reason:String):
		printerr(reason)
		quit(1))
	reader.completed.connect(func(part:Dictionary,_title:String):
		var summary:={"features":part.features.size(),"pairs":0,"matches":0,"review":0,"excluded":0,"with_matches":0}
		for f in part.features:
			var spec:=Screen.requirements(part,f)
			var result:=Screen.compare(tools,spec)
			if (not spec.hold.is_empty() and result.matches!=0) or result.rows.size()!=tools.size():
				printerr("Inconsistent feature review")
				quit(1)
				return
			summary.pairs+=result.rows.size()
			if result.matches>0:
				summary.with_matches+=1
			for key in ["matches","review","excluded"]:
				summary[key]+=result[key]
		print(JSON.stringify(summary))
		quit(0))
	reader.start(path)
