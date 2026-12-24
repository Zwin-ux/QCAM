extends RefCounted
## Lucide 1.8.0 icon data. See docs/LUCIDE-LICENSE.txt.
const SHAPES:={
	"plus":'<path d="M5 12h14M12 5v14"/>',

	"pin":'<path d="m14 3 7 7m-5-5-6 5-5 1 8 8 1-5 5-6M9 15l-6 6"/>',
	"sheet":'<path d="M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h6"/>',
	"work":'<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18"/>',
	"ruler":'<rect x="2" y="7" width="20" height="10" rx="1"/><path d="M6 7v5m3-5v3m3-3v5m3-5v3m3-3v5"/>',
	"more":'<circle cx="12" cy="12" r="10"/><path d="M17 12h.01"/><path d="M12 12h.01"/><path d="M7 12h.01"/>',
	"cube":'<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>',
	"pointer":'<path d="M4.037 4.688a.495.495 0 0 1 .651-.651l16 6.5a.5.5 0 0 1-.063.947l-6.124 1.58a2 2 0 0 0-1.438 1.435l-1.579 6.126a.5.5 0 0 1-.947.063z"/>',
	"orbit":'<path d="M20.341 6.484A10 10 0 0 1 10.266 21.85"/><path d="M3.659 17.516A10 10 0 0 1 13.74 2.152"/><circle cx="12" cy="12" r="3"/><circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/>',
	"fit":'<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/>',
	"folder":'<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
	"slot":'<rect width="21" height="9" x="1.5" y="7.5" rx="4.5"/>',
	"pocket":'<rect width="18" height="18" x="3" y="3" rx="2"/>',
	"hole":'<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="1"/>',
	"close":'<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
	"down":'<path d="m6 9 6 6 6-6"/>',
	"play":'<path d="M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z"/>',
	"pause":'<rect x="14" y="3" width="5" height="18" rx="1"/><rect x="5" y="3" width="5" height="18" rx="1"/>',
	"mill":'<path d="M10 18a1 1 0 0 1 1 1v2a1 1 0 0 1-1 1H5a3 3 0 0 1-3-3 1 1 0 0 1 1-1z"/><path d="M13 10H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1l-.81 3.242a1 1 0 0 1-.97.758H8"/><path d="M14 4h3a1 1 0 0 1 1 1v2a1 1 0 0 1-1 1h-3"/><path d="M18 6h4"/><path d="m5 10-2 8"/><path d="m7 18 2-8"/>',
	"edges":'<path d="M10 22v-8"/><path d="M2.336 8.89 10 14l11.715-7.029"/><path d="M22 14a2 2 0 0 1-.971 1.715l-10 6a2 2 0 0 1-2.138-.05l-6-4A2 2 0 0 1 2 16v-6a2 2 0 0 1 .971-1.715l10-6a2 2 0 0 1 2.138.05l6 4A2 2 0 0 1 22 8z"/>',
	"detail":'<circle cx="11" cy="11" r="8"/><line x1="21" x2="16.65" y1="21" y2="16.65"/><line x1="11" x2="11" y1="8" y2="14"/><line x1="8" x2="14" y1="11" y2="11"/>',
}
static var cache:={}
static func get_icon(key:String,pixels:=18) -> Texture2D:
	var id:=key+str(pixels)
	if not cache.has(id):
		var svg:='<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="white" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.65">%s</svg>'%SHAPES[key]
		var image:=Image.new()
		image.load_svg_from_string(svg,pixels/12.0)
		var icon:=ImageTexture.create_from_image(image)
		icon.set_size_override(Vector2i(pixels,pixels))
		cache[id]=icon
	return cache[id]
