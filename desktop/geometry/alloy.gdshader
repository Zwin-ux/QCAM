shader_type spatial;
render_mode unshaded, cull_disabled;
uniform bool show_selection = true;
varying vec3 stock_point;

float grain(vec2 cell) {
	vec3 p = fract(vec3(cell.xyx) * vec3(0.1031,0.1030,0.0973));
	p += dot(p, p.yzx + 33.33);
	return fract((p.x + p.y) * p.z) - 0.5;
}

void vertex() {
	stock_point = VERTEX;
}

void fragment() {
	vec3 n = normalize(NORMAL);
	// Long lights reflected along a brushed finish. Keep the lay fixed
	// to the workpiece as the orthographic camera moves around it.
	vec3 r = reflect(vec3(0.,0.,-1.), n);
	float key = max(0., dot(n,normalize(vec3(-0.2,0.75,0.64))));
	float broad = smoothstep(-0.5,0.92,r.y);
	float band = pow(abs(dot(r,normalize(vec3(0.83,0.48,0.29)))),8.);
	float glint = 0.5 + 0.5*sin(12.0*r.x + 4.0*r.y + stock_point.x*8.);
	float sheen = 0.5+0.5*cos(7.*stock_point.x + 2.*stock_point.z - 2.*r.y);
	float shade = 0.35 + 0.29*key + 0.22*broad + 0.11*band + 0.14*sheen + 0.048*glint;
	shade += (1.0-key)*0.10*cos(stock_point.x*21.0 + stock_point.z*16.0 + r.y);
	vec3 tint = show_selection ? COLOR.rgb : vec3(0.816,0.812,0.824);
	vec2 uv = vec2(stock_point.x+stock_point.z*0.35,stock_point.z+stock_point.y*1.35);
	float brushed = grain(floor(uv*vec2(21.,1800.))) * 0.042 + grain(floor(uv*vec2(160.,3150.))) * 0.026;
	ALBEDO = tint * (shade+brushed) + vec3(0.022*band + 0.012*glint);
}
