/* ════════════════════════════════════════════════════════════════════════════
   integration.js — wires the Estimates prototype to the FastAPI backend.

   The prototype's own header says its backend seams are the data constants at the
   top of the first <script> block, "each read by a view function and nothing else,
   so replacing a constant with a fetch is a local change." This file does exactly
   that, without editing those 10k lines:

     • HYDRATE  — on entry, fetch every collection from the backend and fill the
                  app's in-memory stores (PRODUCTS, CATEGORIES, PROPOSALS,
                  PROPOSAL_RECORDS, USERS, CLIENTS/LOCATIONS, SUPPLIERS,
                  COMPANY_DATA, COMPANY_TAX, CATALOG_SETTINGS, PROPOSAL_DEFAULTS,
                  GROUP_PERMS) in place, then re-render.

     • MIRROR   — wrap render(): after any change the app makes to those stores,
                  a debounced diff pushes just the changed sections back to the
                  backend (proposals, settings, users, clients, company catalog,
                  group permissions). One hook captures every mutation.

   Load LAST (after the app has defined its globals). The app's data constants are
   global lexical/function bindings, so this script references them by name.

   If the backend is unreachable, hydrate fails safe: the app keeps its seed data
   and mirroring stays OFF, so the seed is never written over the backend.
   ════════════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  // Same-origin: the page is served by the backend at /app, so the API is at root.
  var API_BASE = (location.origin && location.origin !== 'null') ? location.origin : 'http://127.0.0.1:8000';

  var booting = true;                 // true until a successful hydrate — blocks mirror
  var online = false;                 // did the backend answer at least once
  var snap = {};                      // last-sent JSON per section, for change detection
  var mirrorTimer = null;

  /* ── API client ─────────────────────────────────────────────────────────── */
  function actingEmail() {
    try { return (typeof session !== 'undefined' && session.user && session.user.e) || ''; }
    catch (e) { return ''; }
  }

  function api(method, path, body) {
    var headers = { 'Accept': 'application/json' };
    var email = actingEmail();
    if (email) headers['X-User-Email'] = email;
    var opts = { method: method, headers: headers };
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    return fetch(API_BASE + path, opts).then(function (res) {
      if (!res.ok) return res.text().then(function (t) { throw new Error(method + ' ' + path + ' → ' + res.status + ' ' + t); });
      if (res.status === 204) return null;
      var ct = res.headers.get('content-type') || '';
      return ct.indexOf('application/json') >= 0 ? res.json() : res.text();
    });
  }
  var GET = function (p) { return api('GET', p); };
  var PUT = function (p, b) { return api('PUT', p, b); };

  /* ── Helpers to replace a store's contents in place (bindings are const) ──── */
  function fill(arr, items) { arr.length = 0; for (var i = 0; i < items.length; i++) arr.push(items[i]); return arr; }
  function assign(obj, src) { if (src) for (var k in src) if (Object.prototype.hasOwnProperty.call(src, k)) obj[k] = src[k]; return obj; }

  /* ── Field mappers: backend shape → the prototype's shape ─────────────────── */
  function mapProductRow(p) {
    return { id: p.id, mfr: p.mfr, name: p.name, sku: p.sku, price: p.price,
             msrp: p.msrp, cost: p.cost, stock: p.stock, qty: p.qty,
             cat: p.cat, icon: p.icon, lead: p.lead };
  }
  function mapCompanyProduct(p) {
    return { id: p.id, cat: p.cat, mfr: p.mfr, sku: p.sku, name: p.name,
             price: p.price, icon: p.icon, blurb: p.blurb };
  }
  function mapCategory(c) { return { id: c.id, name: c.name, count: c.count, icon: c.icon }; }
  function mapSupplier(s) {
    var o = { n: s.name }; if (s.api) o.api = s.api; if (s.level) o.level = s.level;
    if (s.updated) o.updated = s.updated; if (s.pending) o.pending = true; return o;
  }
  function mapUser(u) {
    return { n: u.name, e: u.email, r: u.role, s: u.status, last: u.last,
             props: u.props, av: u.avatar || '' };
  }
  function mapProposalRow(d) {
    return { id: d.id, title: d.title, customer: d.customer, owner: d.owner,
             status: d.status, value: (d.computed != null ? d.computed : d.value),
             created: d.created, submitted: d.submitted, accepted: d.accepted,
             on: d.on, mod: d.mod, when: d.mod };
  }

  /* ── HYDRATE ──────────────────────────────────────────────────────────────── */
  function hydrate() {
    return Promise.all([
      GET('/catalog/products?company=false'),
      GET('/catalog/products?company=true'),
      GET('/catalog/categories?company=false'),
      GET('/catalog/categories?company=true'),
      GET('/catalog/suppliers'),
      GET('/clients'),
      GET('/settings/users'),
      GET('/settings/tax'),
      GET('/settings/catalog'),
      GET('/settings/proposals'),
      GET('/settings/groups'),
      GET('/proposals/full')
    ]).then(function (r) {
      var seedProducts = r[0], coProducts = r[1], seedCats = r[2], coCats = r[3],
          suppliers = r[4], clients = r[5], users = r[6], tax = r[7], catSet = r[8],
          propDef = r[9], groups = r[10], proposals = r[11];

      if (typeof PRODUCTS !== 'undefined') fill(PRODUCTS, seedProducts.map(mapProductRow));
      if (typeof CATEGORIES !== 'undefined') fill(CATEGORIES, seedCats.map(mapCategory));
      if (typeof COMPANY_DATA !== 'undefined') {
        fill(COMPANY_DATA.products, coProducts.map(mapCompanyProduct));
        fill(COMPANY_DATA.categories, coCats.map(function (c) { return { id: c.id, name: c.name, icon: c.icon }; }));
      }
      if (typeof SUPPLIERS !== 'undefined') fill(SUPPLIERS, suppliers.map(mapSupplier));

      if (typeof CLIENTS !== 'undefined' && typeof LOCATIONS !== 'undefined') {
        var cl = [], locs = [];
        clients.forEach(function (c) {
          cl.push({ id: c.id, kind: c.kind, first: c.first, last: c.last, company: c.company,
                    email: c.email, phone: c.phone, ccProposals: c.cc_proposals || '', ccInvoices: c.cc_invoices || '' });
          (c.locations || []).forEach(function (l) {
            locs.push({ id: l.id, client: c.id, street: l.street, suite: l.suite, city: l.city,
                        state: l.state, country: l.country, postal: l.postal,
                        defLocation: l.def_location, defBilling: l.def_billing });
          });
        });
        fill(CLIENTS, cl); fill(LOCATIONS, locs);
      }

      if (typeof USERS !== 'undefined') fill(USERS, users.map(mapUser));
      if (typeof COMPANY_TAX !== 'undefined') assign(COMPANY_TAX, tax);
      if (typeof CATALOG_SETTINGS !== 'undefined') assign(CATALOG_SETTINGS, catSet);
      if (typeof PROPOSAL_DEFAULTS !== 'undefined') assign(PROPOSAL_DEFAULTS, propDef);

      if (typeof GROUP_PERMS !== 'undefined') {
        GROUP_PERMS.clear();
        groups.forEach(function (g) { GROUP_PERMS.set(g.group, g.perms); });
      }

      if (typeof PROPOSALS !== 'undefined' && typeof PROPOSAL_RECORDS !== 'undefined') {
        PROPOSAL_RECORDS.clear();
        var rows = proposals.map(function (d) {
          var rec = d.record || {};
          // Use the backend record when it actually holds line items. When it is an
          // empty draft (the seed only fills the worked example, #328), leave the
          // cache unset so the prototype's own proposalRecord() generates its rich
          // demo areas on first read — the mirror then persists those back, so the
          // backend becomes the source of truth from the second load onward.
          var hasAreas = rec.areas && rec.areas.length > 0;
          if (hasAreas) PROPOSAL_RECORDS.set(d.id, rec);
          return mapProposalRow(d);
        });
        fill(PROPOSALS, rows);
      }

      online = true;
      captureSnapshots();
      // Baseline proposals from the RAW backend records (empty for un-generated
      // drafts), NOT from proposalPayload() — which would generate the demo areas
      // and bake them into the baseline, so the mirror would think nothing changed
      // and never persist them. With the raw baseline, the first render's mirror
      // pushes whatever the prototype generated, once.
      snap.proposals = JSON.stringify(proposals.map(function (d) {
        return { id: d.id, title: d.title, customer: d.customer, owner: d.owner, status: d.status,
                 value: (d.computed != null ? d.computed : d.value), created: d.created,
                 submitted: d.submitted, accepted: d.accepted, on: d.on, mod: d.mod, record: d.record || {} };
      }));
      booting = false;
    });
  }

  /* ── Snapshot builders (must match what MIRROR sends) ─────────────────────── */
  function proposalPayload() {
    if (typeof PROPOSALS === 'undefined') return [];
    return PROPOSALS.map(function (p) {
      var rec = null;
      try { rec = PROPOSAL_RECORDS.get(p.id) || (typeof proposalRecord === 'function' ? proposalRecord(p.id) : null); }
      catch (e) { rec = PROPOSAL_RECORDS.get(p.id) || null; }
      var customer = p.customer;
      try { if (typeof proposalCustomer === 'function') customer = proposalCustomer(p); } catch (e) {}
      return { id: p.id, title: p.title, customer: customer, owner: p.owner, status: p.status,
               value: p.value, created: p.created, submitted: p.submitted, accepted: p.accepted,
               on: p.on, mod: p.mod, record: rec || {} };
    });
  }
  function clientsPayload() {
    if (typeof CLIENTS === 'undefined') return [];
    return CLIENTS.map(function (c) {
      var locs = (typeof LOCATIONS !== 'undefined') ? LOCATIONS.filter(function (l) { return l.client === c.id; }) : [];
      return { id: c.id, kind: c.kind, first: c.first, last: c.last, company: c.company,
               email: c.email, phone: c.phone, ccProposals: c.ccProposals, ccInvoices: c.ccInvoices,
               locations: locs.map(function (l) {
                 return { id: l.id, street: l.street, suite: l.suite, city: l.city, state: l.state,
                          country: l.country, postal: l.postal, defLocation: l.defLocation, defBilling: l.defBilling };
               }) };
    });
  }
  function groupsPayload() {
    var out = {};
    if (typeof GROUP_PERMS !== 'undefined') GROUP_PERMS.forEach(function (v, k) { out[k] = v; });
    return out;
  }

  function captureSnapshots() {
    snap.proposals = JSON.stringify(proposalPayload());
    snap.tax = JSON.stringify(typeof COMPANY_TAX !== 'undefined' ? COMPANY_TAX : {});
    snap.catalog = JSON.stringify(typeof CATALOG_SETTINGS !== 'undefined' ? CATALOG_SETTINGS : {});
    snap.propDefaults = JSON.stringify(typeof PROPOSAL_DEFAULTS !== 'undefined' ? PROPOSAL_DEFAULTS : {});
    snap.users = JSON.stringify(typeof USERS !== 'undefined' ? USERS : []);
    snap.clients = JSON.stringify(clientsPayload());
    snap.company = JSON.stringify(typeof COMPANY_DATA !== 'undefined' ? COMPANY_DATA.products : []);
    snap.groups = JSON.stringify(groupsPayload());
  }

  /* ── MIRROR ───────────────────────────────────────────────────────────────── */
  function scheduleMirror() {
    if (booting || !online) return;
    clearTimeout(mirrorTimer);
    mirrorTimer = setTimeout(mirror, 700);
  }

  function mirror() {
    if (booting || !online) return;
    var jobs = [];

    var props = JSON.stringify(proposalPayload());
    if (props !== snap.proposals) { snap.proposals = props; jobs.push(PUT('/proposals/sync', JSON.parse(props))); }

    if (typeof COMPANY_TAX !== 'undefined') {
      var tax = JSON.stringify(COMPANY_TAX);
      if (tax !== snap.tax) { snap.tax = tax; jobs.push(PUT('/settings/tax', { value: COMPANY_TAX })); }
    }
    if (typeof CATALOG_SETTINGS !== 'undefined') {
      var cs = JSON.stringify(CATALOG_SETTINGS);
      if (cs !== snap.catalog) { snap.catalog = cs; jobs.push(PUT('/settings/catalog', { value: CATALOG_SETTINGS })); }
    }
    if (typeof PROPOSAL_DEFAULTS !== 'undefined') {
      var pd = JSON.stringify(PROPOSAL_DEFAULTS);
      if (pd !== snap.propDefaults) { snap.propDefaults = pd; jobs.push(PUT('/settings/proposals', { value: PROPOSAL_DEFAULTS })); }
    }
    if (typeof USERS !== 'undefined') {
      var us = JSON.stringify(USERS);
      if (us !== snap.users) { snap.users = us; jobs.push(PUT('/settings/users/sync', USERS)); }
    }
    var cp = JSON.stringify(clientsPayload());
    if (cp !== snap.clients) { snap.clients = cp; jobs.push(PUT('/clients/sync', JSON.parse(cp))); }

    if (typeof COMPANY_DATA !== 'undefined') {
      var co = JSON.stringify(COMPANY_DATA.products);
      if (co !== snap.company) { snap.company = co; jobs.push(PUT('/catalog/company-products/sync', COMPANY_DATA.products)); }
    }
    var gp = JSON.stringify(groupsPayload());
    if (gp !== snap.groups) {
      var prev = {}; try { prev = JSON.parse(snap.groups || '{}'); } catch (e) {}
      var now = JSON.parse(gp); snap.groups = gp;
      Object.keys(now).forEach(function (g) {
        if (JSON.stringify(now[g]) !== JSON.stringify(prev[g])) jobs.push(PUT('/settings/groups/' + encodeURIComponent(g) + '/perms', { perms: now[g] }));
      });
    }

    if (jobs.length) Promise.all(jobs).catch(function (err) { console.warn('[integration] mirror failed:', err.message); });
  }

  /* ── Hook render() so any store change is persisted ───────────────────────── */
  if (typeof window.render === 'function') {
    var origRender = window.render;
    window.render = function () {
      var out = origRender.apply(this, arguments);
      scheduleMirror();
      return out;
    };
  }

  /* ── Hook enterApp() so login (re)hydrates from the backend ───────────────── */
  function hydrateThenRender(announce) {
    return hydrate().then(function () {
      if (typeof render === 'function') render();
      if (announce && typeof toast === 'function') toast('Connected to backend', { variant: 'success', description: 'Live data loaded. Changes now save automatically.' });
    }).catch(function (err) {
      console.warn('[integration] backend offline, running standalone:', err.message);
      if (typeof toast === 'function') toast('Backend offline', { variant: 'warning', description: 'Running on in-memory seed data. Changes will not be saved.' });
    });
  }

  if (typeof window.enterApp === 'function') {
    var origEnterApp = window.enterApp;
    window.enterApp = function () {
      var out = origEnterApp.apply(this, arguments);
      hydrateThenRender(true);
      return out;
    };
  }

  /* ── Kick off: if a session was already restored at boot, hydrate now ─────── */
  try {
    if (typeof session !== 'undefined' && session.user) {
      hydrateThenRender(false);
    }
  } catch (e) { /* auth screen showing — the enterApp hook will handle it */ }

  // Expose a tiny handle for debugging in the console.
  window.__ESTIMATES_BACKEND__ = {
    base: API_BASE,
    hydrate: hydrate,
    mirror: mirror,
    status: function () { return { online: online, booting: booting }; }
  };
})();
