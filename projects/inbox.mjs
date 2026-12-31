// The browser never gets a database password. RLS also verifies the owner on each operation.
const fields = {
  plate: 'length width thickness corner_radius hole_diameter inset_x inset_y slot_length slot_width',
  flange: 'diameter thickness bore_diameter bolt_circle bolt_count hole_diameter',
  angle: 'length width height thickness hole_diameter inset_x',
};

function checked(part) {
  if (part?.units !== 'mm' || typeof part.kind !== 'string' || !Object.hasOwn(fields, part.kind)) {
    throw new Error('Use a millimetre part exported from Create.');
  }
  const names = fields[part.kind].split(' ');
  if (Object.keys(part).length !== names.length + 2 ||
      names.some(k => !Number.isFinite(part[k]) || part[k] < 0 || part[k] > 500)) {
    throw new Error('Use an unmodified .qpart file.');
  }
  return Object.freeze(part);
}

export function parsePart(text) {
  if (typeof text !== 'string' || text.length > 8192) throw new Error('Part too large.');
  const part = checked(JSON.parse(text));
  // Create writes a flat numeric record with literal keys. Reject duplicates and escaped keys.
  if (text.includes('\\') || text.split(':').length !== Object.keys(part).length + 1) {
    throw new Error('Unexpected part fields.');
  }
  return part;
}

function unpack(result) {
  if (!result || result.error) throw new Error('Request failed. Refresh your inbox.');
  return result.data;
}

export async function openInbox(client) {
  const session = async () => unpack(await client.auth.getSession());
  const initial = await session();
  if (!initial) return null;
  const owner = initial.user?.id;
  const login = initial.session?.id;
  if (!owner || !login) throw new Error('Sign in again.');
  let active = true;
  const current = async () => {
    const value = await session();
    if (!active || owner !== value?.user?.id || login !== value?.session?.id) {
      active = false;
      throw new Error('Sign-in changed. Reopen your inbox.');
    }
  };
  const table = () => client.from('create_inbox');
  const query = async run => {
    await current();
    const rows = unpack(await run());
    await current();
    return rows;
  };
  const columns = 'item_id,slot,part,saved_at';
  const rows = await query(() => table().select(columns).eq('owner_id', owner)
    .order('saved_at', { ascending: false }).limit(100));
  const items = rows.map(row => Object.freeze({ ...row, part: checked(row.part) }));
  const slot = Array.from({ length: 100 }, (_, i) => i + 1).find(n => !items.some(row => row.slot === n));
  return {
    identity: initial.user.email || initial.user.name || owner,
    items: Object.freeze(items),
    full: !slot,
    close() { active = false; },
    prepare(text) {
      if (!slot || !active) throw new Error('Refresh your inbox or remove an old part.');
      const part = parsePart(text);
      const item_id = crypto.randomUUID();
      return {
        part,
        async save() {
          const row = { owner_id: owner, item_id, slot, part };
          const result = await query(() => table().insert(row).select('item_id').single());
          if (result?.item_id !== item_id) throw new Error('Refresh to check the saved part.');
        },
      };
    },
    async download(item) {
      if (!items.includes(item)) throw new Error('Choose a saved part.');
      const row = await query(() => table().select('part').eq('owner_id', owner)
        .eq('item_id', item.item_id).eq('saved_at', item.saved_at).single());
      return JSON.stringify(checked(row.part), null, 2) + '\n';
    },
    async remove(item) {
      if (!items.includes(item)) throw new Error('Choose a saved part.');
      const row = await query(() => table().delete().eq('owner_id', owner)
        .eq('item_id', item.item_id).eq('saved_at', item.saved_at).select('item_id').single());
      if (row?.item_id !== item.item_id) throw new Error('Refresh to check your inbox.');
    },
  };
}
