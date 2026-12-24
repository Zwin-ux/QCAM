shader_type spatial;
render_mode unshaded, cull_disabled, depth_draw_never, depth_test_disabled, fog_disabled;
uniform sampler2D screen : hint_screen_texture, repeat_disable, filter_nearest;
uniform sampler2D depth : hint_depth_texture, repeat_disable, filter_nearest;

void vertex() {
	POSITION = vec4(VERTEX.xy,1.0,1.0);
}

// Orthographic depth differences reveal local recesses. Test opposite
// samples in pairs so a sloped flat face does not count as a corner.
void fragment() {
	vec2 p = SCREEN_UV;
	float z = texture(depth,p).r;
	vec3 rgb = texture(screen,p).rgb;
	if (z > 0.001) {
		float pixel = abs(PROJECTION_MATRIX[2][2] / PROJECTION_MATRIX[1][1]) / VIEWPORT_SIZE.y;
		float occ = 0.0;
		float rim = 0.0;
		float angle = fract(dot(FRAGCOORD.xy,vec2(0.754877,0.56984))) * 3.141593;
		vec2 unit_dir = vec2(cos(angle),sin(angle));
		for (int i=0; i<14; ++i) {
			float t = float(i)/14.;
			float radius = 1.2 + 0.046 * VIEWPORT_SIZE.y * t*t;
			vec2 offset = unit_dir * radius / VIEWPORT_SIZE;
			float a = (texture(depth,p+offset).r-z) / pixel;
			float b = (texture(depth,p-offset).r-z) / pixel;
			float bend = (a+b)/radius;
			occ += smoothstep(0.06,1.8,bend)*smoothstep(0.15,0.9,max(a,b)/radius);
			if (i < 4) {
				rim += smoothstep(0.2,2.0,-bend);
			}
			unit_dir=vec2(0.3624*unit_dir.x-0.9320*unit_dir.y,0.9320*unit_dir.x+0.3624*unit_dir.y);
		}
		rgb *= 1.0-0.58*occ/14.;
		rgb += vec3(0.41)*rim/4.;
	}
	ALBEDO=rgb;
}
