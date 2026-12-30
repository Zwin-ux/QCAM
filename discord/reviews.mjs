const lifetime = 15 * 60_000;
const groups = {
  plate: {
    size: ['length', 'width', 'thickness', 'corner_radius'],
    features: ['slot_length', 'slot_width', 'hole_diameter', 'inset_x', 'inset_y'],
  },
  flange: {
    size: ['diameter', 'thickness', 'bore_diameter'],
    features: ['bolt_circle', 'bolt_count', 'hole_diameter'],
  },
  angle: { size: ['length', 'width', 'height', 'thickness'], features: ['hole_diameter', 'inset_x'] },
};

export function label(field) {
  return field[0].toUpperCase() + field.slice(1).replaceAll('_', ' ');
}

export function edit(spec, fields) {
  if (!fields.length) return null;
  const next = { ...spec };
  const seen = new Set();
  for (const { custom_id: name, value } of fields) {
    if (!groups[spec.kind].size.includes(name) && !groups[spec.kind].features.includes(name)) return null;
    if (seen.has(name) || typeof value !== 'string' || !/^(?:\d+|\d*\.\d{1,9})$/.test(value)
        || value.length > 14 || Number(value) > 500) return null;
    if (name === 'bolt_count' && (!/^\d+$/.test(value) || Number(value) > 16)) return null;
    seen.add(name);
    next[name] = Number(value);
  }
  return next;
}

function controls({ id, share, votes, before }) {
  const button = (action, label, style = 2) => ({ type: 2, style, label, custom_id: 'q:' + id + ':' + action });
  const tools = [button('size', 'Edit size', 1), button('features', 'Edit features'), button('turn', 'Turn 90°')];
  const rows = [{ type: 1, components: tools }];
  if (share) {
    const yes = [...votes.values()].filter(vote => vote.choice === 'yes').length;
    rows.push({ type: 1, components: [
      button('yes', 'Looks good · ' + yes, 3), button('no', 'Needs changes · ' + (votes.size - yes)),
    ] });
  } else {
    tools.push(button('share', before ? 'Share both versions' : 'Share for review', 3));
  }
  return rows;
}

function modal(card, action, user, fields) {
  return { type: 9, data: {
    title: action === 'size' ? 'Edit size' : 'Edit features',
    custom_id: ['q', card.id, action, user].join(':'),
    components: fields.map(name => ({
      type: 18, label: label(name) + (name === 'bolt_count' ? '' : ' (mm)'),
      component: {
        type: 4, style: 1, custom_id: name, required: true, max_length: 14, value: String(card.spec[name]),
      },
    })),
  } };
}

// Store only the two dimension sets and bounded interaction metadata. Rebuild geometry on demand.
export function reviews(now) {
  const cards = new Map();

  function save({ id, owner, channel, share, turn = 0 }, model) {
    const card = {
      id, owner, channel, share, turn, spec: model.spec, before: model.before?.spec,
      votes: new Map(), expires: now() + lifetime,
    };
    cards.set(id, card);
    setTimeout(() => cards.delete(id), lifetime).unref();
    return controls(card);
  }

  function action(event, user) {
    const data = event.data;
    const match = typeof data?.custom_id === 'string'
      && /^q:(\d{1,20}):(size|features|turn|share|yes|no)(?::(\d{1,20}))?$/.exec(data.custom_id);
    const invalid = { error: 'This control is unavailable. Run /qcam again.' };
    if (!match) return invalid;
    const [, id, name, opener] = match;
    const card = cards.get(id);
    if (!card || now() >= card.expires || card.channel !== event.channel_id
        || (!card.share && user !== card.owner)) return invalid;
    const { spec, turn, before, votes } = card;
    const fields = groups[spec.kind][name];

    if (event.type === 5) {
      if (!fields || user !== opener || !Array.isArray(data.components)
          || data.components.length !== fields.length) return invalid;
      const inputs = data.components.map(row => row?.type === 18 && row.component);
      if (!inputs.every(input => input?.type === 4 && fields.includes(input.custom_id))) return invalid;
      const updated = edit(spec, inputs);
      if (!updated) return { error: 'Enter each dimension once, in mm from 0 to 500. Use a whole bolt count up to 16.' };
      if (fields.every(key => spec[key] === updated[key])) return { error: 'No dimensions changed.' };
      return { spec: updated, before: spec, turn, share: false };
    }

    if (event.type !== 3 || data.component_type !== 2 || opener) return invalid;
    if (fields) return { reply: modal(card, name, user, fields) };
    if (name === 'turn') return { spec, before, turn: (turn + 1) % 4, share: false };
    if (name === 'share' && !card.share) return { spec, before, turn, share: true };
    if (card.share && (name === 'yes' || name === 'no')) {
      const last = votes.get(user);
      if (last && BigInt(event.id) <= BigInt(last.id)) return invalid;
      if (!last && votes.size >= 100) return { error: 'This review has reached 100 voters.' };
      votes.set(user, { id: event.id, choice: name });
      return { reply: { type: 7, data: { components: controls(card), allowed_mentions: { parse: [] } } } };
    }
    return invalid;
  }

  return { save, action };
}
