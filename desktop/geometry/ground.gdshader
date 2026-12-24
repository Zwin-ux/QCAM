shader_type spatial;
render_mode unshaded, depth_draw_never;

// Soft grounding under the bounds. Excluded from picking and motion checks.
void fragment() {
	vec2 edge = abs(UV - 0.5) - vec2(0.317, 0.29);
	float d = length(max(edge, vec2(0.0)));
	ALBEDO = vec3(0.13, 0.18, 0.21);
	ALPHA = 0.43 * exp(-113.0 * d * d);
}
