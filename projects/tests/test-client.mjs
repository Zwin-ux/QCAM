export const session = (id, login) => ({ user: { id, email: id + '@example.test' }, session: { id: login } });

export function fixture(assert) {
  const state = { session: session('alice', 'first'), rows: [], requests: [] };
  state.client = {
    auth: {
      getSession: async () => ({ data: state.session }),
      signOut: async () => { state.session = null; return { data: {} }; },
      signIn: { social: async input => { state.provider = input; return { data: {} }; } },
    },
    from(name) {
      assert.equal(name, 'create_inbox');
      const filters = {};
      return {
        eq(field, value) { filters[field] = value; return this; },
        insert(value) { this.newRow = value; return this; },
        delete() { this.remove = true; return this; },
        select() { return this; },
        order() { return this; },
        limit(n) { assert.equal(n, 100); return this.execute(); },
        single() { return this.execute(true); },
        async execute(single) {
          state.requests.push(this.newRow || filters);
          assert.equal(this.newRow?.owner_id || filters.owner_id, state.session.user.id);
          if (this.newRow) {
            if (state.rows.some(r => r.slot === this.newRow.slot)) return { error: { code: '23505' } };
            const row = { ...this.newRow, saved_at: new Date(0).toISOString() };
            state.rows.push(row);
            return { data: row };
          }
          const matches = state.rows.filter(row => Object.entries(filters).every(([k,v]) => row[k] === v));
          if (single && matches.length !== 1) return { error: {} };
          if (this.remove) state.rows = state.rows.filter(row => !matches.includes(row));
          if (state.afterRead) state.afterRead();
          return { data: single ? matches[0] : matches };
        },
      };
    },
  };
  return state;
}
