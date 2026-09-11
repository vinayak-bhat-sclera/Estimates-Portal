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
  /* Restore points, by proposal id, newest first. The app reads this through its
     proposalVersions() seam; it is filled from /proposals/full on hydrate and
     refreshed for the open proposal after each mirror that actually wrote. */
  var versions = {};
  var restoring = false;              // suppresses the mirror mid-restore

  /* ── API client ─────────────────────────────────────────────────────────── */
  /* sessionStorage, matching where the app keeps its own session: estimators share
     workstations, and a token in localStorage outlives the person who typed the
     password for it. */
  var TOKEN_KEY = 'aurora.token';
  function authToken() {
    try { return sessionStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; }
  }
  function setAuthToken(t) {
    try { if (t) sessionStorage.setItem(TOKEN_KEY, t); else sessionStorage.removeItem(TOKEN_KEY); }
    catch (e) { /* private mode — the session simply does not survive a reload */ }
  }

  function api(method, path, body) {
    var headers = { 'Accept': 'application/json' };
    /* The bearer token, and nothing else. The old X-User-Email header is gone: it
       named the acting user without proving anything, so any caller could be anyone
       by editing one header — and every change the history attributed to a person
       was only ever a claim. */
    var token = authToken();
    if (token) headers['Authorization'] = 'Bearer ' + token;
    /* no-store, deliberately. These are live collections, and a hydrate served a
       cached /proposals/full boots the app onto a stale picture of the data it is
       about to start mirroring back. Seen in practice: snapshots written between two
       page loads were missing from the second one until a hard reload. */
    var opts = { method: method, headers: headers, cache: 'no-store' };
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    return fetch(API_BASE + path, opts).then(function (res) {
      /* A rejected token is not a failed request to retry — it is the end of the
         session. Anything else would leave the app editing a proposal it can no
         longer save, quietly, until the user closed the tab.

         Except at the sign-in door: /auth/login answers 401 for a wrong password,
         and treating that as a lost session tore down the very machinery needed for
         the next attempt — the first typo locked the user out until they reloaded. */
      if (res.status === 401 && path.indexOf('/auth/login') !== 0) { onSessionLost(); }
      if (!res.ok) return res.text().then(function (t) { throw new Error(method + ' ' + path + ' → ' + res.status + ' ' + t); });
      if (res.status === 204) return null;
      var ct = res.headers.get('content-type') || '';
      return ct.indexOf('application/json') >= 0 ? res.json() : res.text();
    });
  }
  /* Called once when the server stops accepting our token. Guarded, because a
     hydrate fires a dozen requests at once and all of them will fail together. */
  var sessionLost = false;
  function onSessionLost() {
    if (sessionLost) return;
    sessionLost = true;
    setAuthToken('');
    online = false; booting = true;      // stop the mirror pushing at a closed door
    if (typeof toast === 'function') toast('Your session has ended', {
      variant: 'warning', description: 'Sign in again to carry on.' });
    if (typeof signOut === 'function') setTimeout(signOut, 0);
  }

  var GET = function (p) { return api('GET', p); };
  var PUT = function (p, b) { return api('PUT', p, b); };
  var POST = function (p, b) { return api('POST', p, b); };

  /* ── Helpers to replace a store's contents in place (bindings are const) ──── */
  function fill(arr, items) { arr.length = 0; for (var i = 0; i < items.length; i++) arr.push(items[i]); return arr; }
  function assign(obj, src) { if (src) for (var k in src) if (Object.prototype.hasOwnProperty.call(src, k)) obj[k] = src[k]; return obj; }

  /* ── Field mappers: backend shape → the prototype's shape ─────────────────── */
  function mapProductRow(p) {
    return { id: p.id, mfr: p.mfr, name: p.name, sku: p.sku, price: p.price,
             msrp: p.msrp, cost: p.cost, stock: p.stock, qty: p.qty,
             cat: p.cat, icon: p.icon, lead: p.lead };
  }
  /* Company brands have no AV-iQ manufacturer id, and the page needs one.

     productApproved() tests `approvedMfrs.includes(Number(p.mfrId))` while the toggle
     removes with `indexOf`. For a company item both sides see NaN — and includes()
     matches NaN where indexOf() never does, so approval went on and would not come
     off. Worse, NaN is the SAME key for every company item, so approving one part
     would have approved all of them.

     Giving each brand a stable id of its own settles both: the value is a real
     number, so the two tests agree, and it differs per brand. Negative, so it can
     never collide with an AV-iQ manufacturer id, which are positive. */
  function companyMfrId(name) {
    var key = String(name || '').trim().toLowerCase();
    if (!key) return -1;
    var h = 0;
    for (var i = 0; i < key.length; i++) {
      h = (h * 31 + key.charCodeAt(i)) | 0;      // |0 keeps it a 32-bit int
    }
    return -Math.abs(h) - 2;                      // -1 is taken by the unnamed case
  }

  function mapCompanyProduct(p) {
    return { id: p.id, cat: p.cat, mfr: p.mfr, sku: p.sku, name: p.name,
             price: p.price, msrp: p.msrp, cost: p.cost, stock: p.stock,
             icon: p.icon, blurb: p.blurb, lead: p.lead,
             /* `img` is the name galleryPanel() reads, so an uploaded picture shows
                on the product page without that function being touched. */
             img: p.image_url || '',
             mfrId: companyMfrId(p.mfr),
             recurring_service: !!p.recurring_service, tax_exempt: !!p.tax_exempt,
             sell_mode: p.sell_mode, sell_value: p.sell_value,
             cost_mode: p.cost_mode, cost_value: p.cost_value };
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

      versions = {};
      proposals.forEach(function (d) { versions[d.id] = d.versions || []; });

      if (typeof PROPOSALS !== 'undefined' && typeof PROPOSAL_RECORDS !== 'undefined') {
        PROPOSAL_RECORDS.clear();
        var rows = proposals.map(function (d) {
          var rec = d.record || {};
          var hasAreas = rec.areas && rec.areas.length > 0;

          /* EVERY proposal is cached, empty ones included.
 
             This used to leave the cache unset for a proposal with no line items, so
             that the prototype's own proposalRecord() would generate rich demo areas
             for it on first read and the mirror would persist them. That was right
             while the AV-iQ catalog was seeded into the page: the generator picks its
             parts out of PRODUCTS.
 
             PRODUCTS is empty now — the catalog is fetched live rather than stored —
             so the generator picks `undefined` and throws on `p.id`. It runs inside
             proposalValue(), which the proposals list calls for every row, so one
             empty draft took down render() for the whole page: Proposals stopped
             loading and every other route that lists a proposal went with it.
 
             Caching the server's record instead means the generator is never reached.
             An empty draft now reads as what it is — the backend is the source of
             truth, and inventing line items for a proposal somebody deliberately left
             blank was never the right answer once there was a backend to ask. */
          PROPOSAL_RECORDS.set(d.id, hasAreas ? rec
            : (typeof blankProposal === 'function' ? assign(blankProposal(), rec) : rec));
          return mapProposalRow(d);
        });
        fill(PROPOSALS, rows);
      }

      online = true;
      window.__ESTIMATES_VERSIONS__ = VERSION_SEAM;
      /* Needed by the catalog buttons, which have to know whether the open category
         is one of ours. Fire-and-forget: a failure only costs the buttons. */
      loadCatTree().then(function () {
        if (typeof render === 'function') render({ keepScroll: true });
      }).catch(function () {});
      /* Before the first render, so no Revert button is ever drawn dead. */
      seeded = {}; injectedVersions = {};
      if (typeof PROPOSALS !== 'undefined') PROPOSALS.forEach(function (p) {
        ensureSeedSnapshots(p.id);
      });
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
  /* The record as it should be STORED, which is not the record the app is holding.

     The app keeps a revision snapshot on every history entry that carries a document
     — `e.snap`, a whole copy of the proposal — because that is what its Revert swaps
     in. Those must not go to the server inside the record: each one is a full copy of
     the thing containing it, so a proposal with ten submissions weighs about seven
     times what it should, and the mirror PUTs the WHOLE proposal set on every
     debounced save. Measured on this data: 107 KB becomes 448 KB, and grows again
     with every revert.

     They do not need to travel, either. Snapshots are exactly what `proposal_versions`
     already holds, and they come back from /proposals/{id}/versions?records=true —
     see attachSnapshots(). So the wire carries the proposal, and the snapshots stay
     where snapshots belong.

     Entries this file injected (marked `__v`) are dropped for the same reason: they
     are a view OF the version table, not part of the proposal's own log. */
  function outboundRecord(rec) {
    if (!rec) return {};
    var out = {}, k;
    for (k in rec) if (Object.prototype.hasOwnProperty.call(rec, k)) out[k] = rec[k];
    if (Array.isArray(rec.history)) {
      out.history = rec.history.filter(function (e) { return !e.__v; }).map(function (e) {
        if (!e || !e.snap) return e;
        var copy = {}, j;
        for (j in e) if (Object.prototype.hasOwnProperty.call(e, j) && j !== 'snap') copy[j] = e[j];
        return copy;
      });
    }
    return out;
  }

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
               on: p.on, mod: p.mod, record: outboundRecord(rec) };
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
    if (booting || !online || restoring) return;
    clearTimeout(mirrorTimer);
    mirrorTimer = setTimeout(mirror, 700);
  }

  function mirror() {
    if (booting || !online || restoring) return;
    var jobs = [];

    var props = JSON.stringify(proposalPayload());
    if (props !== snap.proposals) {
      snap.proposals = props;
      /* This IS the autosave, so it is also where restore points come from — the
         backend snapshots any proposal whose content moved. Refresh the open one's
         list once the write lands, so opening History straight after an edit shows
         the version that edit produced. */
      jobs.push(PUT('/proposals/sync', JSON.parse(props)).then(refreshOpenVersions));
    }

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

  /* ── VERSIONS — the restore points behind the history timeline ─────────────── */
  function openProposalId() {
    try { return (typeof state !== 'undefined' && state.editing != null) ? state.editing : null; }
    catch (e) { return null; }
  }

  /* Only the open proposal. The timeline can only be looking at one of them, and
     re-listing all nineteen after every keystroke-debounce would be a lot of work
     to keep eighteen lists nobody is reading up to date. */
  function refreshOpenVersions() {
    var id = openProposalId();
    if (id == null) return null;
    return GET('/proposals/' + id + '/versions').then(function (list) {
      var before = JSON.stringify(versions[id] || []);
      versions[id] = list || [];
      /* Re-render only when the list actually moved. The History modal may be open
         and needs to pick the new entry up, but a render that changes nothing would
         still cost a repaint on every save. */
      if (JSON.stringify(versions[id]) === before) return;
      if (typeof refreshModal === 'function' && typeof state !== 'undefined' && state.modal === 'history') {
        refreshModal();
      } else if (typeof render === 'function') {
        render({ keepScroll: true });
      }
    }).catch(function () { /* the list is a convenience; failing to refresh it is not an error */ });
  }

  /* Which stage a logged event opened. A server snapshot knows the status it was
     taken in; this is how that meets the entry that put the proposal there. */
  var EVENT_STAGE = {
    'Created': 'draft', 'Cloned': 'draft', 'Set Draft': 'draft',
    'Submitted': 'submitted', 'Changes Required': 'changes', 'Accepted': 'accepted',
    'Declined': 'declined', 'Expired': 'expired', 'Completed': 'completed'
  };

  /* ── Revision snapshots ────────────────────────────────────────────────────
     The app's Revert reads `e.snap` off a history entry and swaps that record in.
     Two things have to happen for those to exist here that do not happen by
     themselves:

     1. The app fills them in buildProposalRecord() — which hydrate BYPASSES, because
        the record arrives from the server already built. Left alone, every Revert
        button on every existing proposal answers "Nothing to revert to". So the
        app's own seedSnapshots() is called explicitly once the records are in.

     2. Those seeded ones are reconstructions, deterministic from the proposal
        number. The REAL revisions are on the server, in proposal_versions, and they
        are the ones a revert should land on where they exist — so they are fetched
        when the history opens and laid over the top. */
  var seeded = {};                    // proposals whose reconstructions have been made
  var injectedVersions = {};          // proposal -> version ids already on its log

  function ensureSeedSnapshots(id) {
    if (seeded[id] || typeof seedSnapshots !== 'function') return;
    var rec = (typeof PROPOSAL_RECORDS !== 'undefined') ? PROPOSAL_RECORDS.get(id) : null;
    var row = (typeof PROPOSALS !== 'undefined')
      ? PROPOSALS.find(function (p) { return p.id === id; }) : null;
    if (!rec || !row || !Array.isArray(rec.history)) return;
    seeded[id] = true;                // once per session: the reconstructions are
    try { seedSnapshots(rec, row); }  // derived from the CURRENT record, and redoing
    catch (e) { /* never block a render on a demo nicety */ }   // them mid-session
  }                                                             // would shift history

  /* Real snapshots from the version table, laid over the reconstructions.

     A version taken at the same moment as a logged event becomes THAT event's
     snapshot — it is a copy of the proposal as the event describes it, which is
     exactly what the entry claims to have. Versions with no matching event (every
     autosave) become entries of their own, so a save is somewhere you can get back
     to even though it is deliberately not a milestone. */
  function attachSnapshots(id) {
    return GET('/proposals/' + id + '/versions?records=true').then(function (list) {
      var rec = (typeof PROPOSAL_RECORDS !== 'undefined') ? PROPOSAL_RECORDS.get(id) : null;
      if (!rec || !Array.isArray(rec.history)) return;
      var mine = injectedVersions[id] || (injectedVersions[id] = {});
      var added = 0;

      /* Newest first, and one snapshot per stage: the first version seen for a
         stage is the latest state that stage reached, which is what "everything you
         did while it was a draft" means. */
      var claimedStage = {};
      (list || []).forEach(function (v) {
        if (!v || !v.record || !v.stage) return;
        if (claimedStage[v.stage]) return;

        /* The entry that OPENED this stage: the newest logged event at or before the
           snapshot whose own stage matches. Matching on the stage rather than on the
           clock is what stops today's snapshot being hung on a submission from
           January — the two share no status, so they never pair. */
        var owner = null;
        for (var i = rec.history.length - 1; i >= 0; i--) {
          var e = rec.history[i];
          if (e.__v) continue;
          if (EVENT_STAGE[e.event] !== v.stage) continue;
          if ((e.at || e.on) > v.at) continue;
          owner = e; break;
        }
        if (!owner) return;
        claimedStage[v.stage] = true;
        owner.snap = { rec: v.record, status: v.status || null };
        added++;
      });

      if (!added) return;
      /* By the clock. Stable, so an injected save and the event it sits beside keep
         the order they are given when both are stamped to the same minute. */
      rec.history.sort(function (a, b) {
        var x = a.at || a.on || '', y = b.at || b.on || '';
        return x < y ? -1 : x > y ? 1 : 0;
      });
      /* refreshModal(), not render(). An open dialog in this build is a one-shot
         string handed to openModal — render() redraws the page behind it and leaves
         the dialog exactly as it was, so the entries just added would not appear
         until it was closed and opened again. */
      if (typeof refreshModal === 'function' && typeof state !== 'undefined' && state.modal === 'history') {
        refreshModal();
      } else if (typeof render === 'function') {
        render({ keepScroll: true });
      }
    }).catch(function () { /* the reconstructions still stand */ });
  }

  /* Server truth for one proposal, back into the app's stores. Used after a restore,
     when the record on screen is no longer the record of record. */
  function applyProposal(d) {
    if (typeof PROPOSAL_RECORDS !== 'undefined') PROPOSAL_RECORDS.set(d.id, d.record || {});
    if (typeof PROPOSALS !== 'undefined') {
      var row = PROPOSALS.find(function (p) { return p.id === d.id; });
      if (row) assign(row, mapProposalRow(d));
    }
    versions[d.id] = d.versions || [];
  }

  function restoreVersion(proposalId, versionId, atLabel) {
    if (restoring) return null;
    restoring = true;                       // hold the mirror off the stale record
    clearTimeout(mirrorTimer);
    if (typeof closeModal === 'function') closeModal();

    return POST('/proposals/' + proposalId + '/versions/' + versionId + '/restore')
      .then(function (detail) {
        applyProposal(detail);
        restoring = false;
        /* Re-baseline BEFORE anything can schedule a push. Without this the next
           mirror would diff the restored record against the pre-restore snapshot,
           conclude it had changed, and send the state we just undid straight back
           over the top of the restore. */
        captureSnapshots();
        if (typeof render === 'function') render();
        if (typeof toast === 'function') toast('Retrieved ' + (atLabel || detail.mod), {
          variant: 'success',
          description: 'The version you were on was saved first, so this can be undone from History.' });
        return detail;
      })
      .catch(function (err) {
        restoring = false;
        console.warn('[integration] restore failed:', err.message);
        if (typeof toast === 'function') toast('Could not retrieve that version', {
          variant: 'error', description: err.message });
        return null;
      });
  }

  /* The app's proposalVersions() seam. PUBLISHED ONLY ONCE HYDRATE SUCCEEDS — with
     nothing there the timeline falls back to saying restoring needs a snapshot the
     server holds, which is exactly right for an app running on its in-memory seed
     with no server behind it. */
  var VERSION_SEAM = {
    list: function (id) { return versions[id] || []; },
    // Oldest on file, for saying how far back the history actually goes.
    earliest: function (id) { var l = versions[id] || []; return l.length ? l[l.length - 1] : null; },
    refresh: refreshOpenVersions,
    restore: restoreVersion,
  };

  /* Once a proposal is won, its salesperson is part of the record of who won it —
     commission, follow-up and the account relationship all hang off that name, and
     reassigning it afterwards rewrites them. The API refuses the change (409); this
     is so the control does not offer something that will be refused. */
  var OWNER_LOCKED = { accepted: 1, completed: 1 };

  function lockSalesperson() {
    var btn = document.getElementById('filt-np-owner');
    if (!btn) return;
    var row = null;
    try { row = PROPOSALS.find(function (p) { return p.id === state.editing; }); } catch (e) {}
    if (!row || !OWNER_LOCKED[row.status]) return;
    btn.disabled = true;
    btn.setAttribute('aria-disabled', 'true');
    btn.title = 'The salesperson cannot be changed once a proposal is ' + row.status + '.';
  }

  /* ── Hook render() so any store change is persisted ───────────────────────── */
  if (typeof window.render === 'function') {
    var origRender = window.render;
    window.render = function () {
      var out = origRender.apply(this, arguments);
      lockSalesperson();
      injectItemButtons();
      relabelClientEdit();
      scheduleMirror();
      return out;
    };
  }

  /* ── Managing the company catalog from the Catalog page ────────────────────
     The company tree — Custom Parts, Labor, Fees and any tier beneath them — is the
     one catalog this system stores, and until now it could only be changed through
     the API. This adds the UI: an "Add category" button on the Catalog page and a
     dialog carrying exactly the columns the row has.

     Built HERE rather than in index.html on purpose. index.html is a generated design
     build that gets replaced wholesale; anything added to it has to be re-applied by
     hand every time, which has already cost this project twice. Everything below
     attaches through seams that survive a rebuild: a button injected after render, a
     modal registered on RECORD_MODALS, and action names the app will never claim.

     RECORD_MODALS by BARE NAME — a top-level `const` never becomes a property of
     window, so `window.RECORD_MODALS` is undefined and a guard on it passes
     silently. See ONBOARDING §9. */

  var CAT_KINDS = [['parts', 'Parts'], ['labor', 'Labor'], ['fees', 'Fees']];
  var CAT_ROOTS = { 'co-custom': 1, 'co-labor': 1, 'co-fees': 1 };
  var catTree = [];

  function loadCatTree() {
    return GET('/catalog/custom/categories').then(function (t) { catTree = t || []; return catTree; });
  }

  /* Flattened for a <select>, depth shown by indent. The API returns a tree; a picker
     needs a list, and the indent is what stops "Programming" reading as a root
     alongside "Labor". */
  function catOptions(nodes, depth, out) {
    out = out || [];
    (nodes || []).forEach(function (n) {
      var pad = depth ? new Array(depth + 1).join(' ') + '└ ' : '';
      out.push({ id: n.id, label: pad + n.name, kind: n.kind });
      catOptions(n.children, (depth || 0) + 1, out);
    });
    return out;
  }

  function findCat(nodes, id) {
    for (var i = 0; i < (nodes || []).length; i++) {
      if (nodes[i].id === id) return nodes[i];
      var hit = findCat(nodes[i].children, id);
      if (hit) return hit;
    }
    return null;
  }

  /* The dialog. Every field is a column on the row it writes. */
  function customCatModal() {
    var d = state.draft || {};
    var isNew = !d.id;
    var kindLocked = !isNew || !!d.parent_id;
    var inherited = d.parent_id ? (findCat(catTree, d.parent_id) || {}).kind : null;
    var kind = kindLocked ? (inherited || d.kind || 'parts') : (d.kind || 'parts');

    var parentOpts = ['<option value="">— A new top-level category —</option>']
      .concat(catOptions(catTree, 0)
        .filter(function (o) { return o.id !== d.id; })
        .map(function (o) {
          return '<option value="' + esc(o.id) + '"' +
                 (o.id === d.parent_id ? ' selected' : '') + '>' + esc(o.label) + '</option>';
        })).join('');

    var kindOpts = CAT_KINDS.map(function (k) {
      return '<option value="' + k[0] + '"' + (k[0] === kind ? ' selected' : '') + '>' + k[1] + '</option>';
    }).join('');

    var hint = kindLocked
      ? 'Inherited from the category above it. Labour is never bucket-discounted, so a sub-category cannot choose its own.'
      : 'How everything filed in this branch is priced.';

    return '<div class="modal__head">' +
        '<span class="modal__eyebrow">Company catalog</span>' +
        '<h2 class="modal__title" id="m-title">' +
          esc(isNew ? 'New category' : (d.name || 'Category')) + '</h2>' +
        (!isNew && !CAT_ROOTS[d.id]
          ? '<button class="modal__remove" data-act="cc-delete">Delete</button>' : '') +
        modalX() +
      '</div>' +
      '<div class="modal__body">' +
        '<div class="formgrid">' +
          '<label class="field">' +
            '<span class="field__label">Name</span>' +
            '<input class="input" id="cc-name" data-ccfield="name" autocomplete="off" ' +
                   'placeholder="Programming" value="' + esc(d.name || '') + '">' +
            (state.draftError === 'name'
              ? '<span class="field__error">A category needs a name.</span>' : '') +
          '</label>' +
          '<label class="field">' +
            '<span class="field__label">Sits under</span>' +
            '<select class="select" data-ccfield="parent_id">' + parentOpts + '</select>' +
            '<span class="field__hint">Where it appears in the catalog tree.</span>' +
          '</label>' +
          '<label class="field">' +
            '<span class="field__label">Pricing bucket</span>' +
            '<select class="select" data-ccfield="kind"' + (kindLocked ? ' disabled' : '') + '>' +
              kindOpts + '</select>' +
            '<span class="field__hint">' + hint + '</span>' +
          '</label>' +
          '<div class="formgrid formgrid--2">' +
            '<label class="field">' +
              '<span class="field__label">Icon (Optional)</span>' +
              '<input class="input" data-ccfield="icon" autocomplete="off" ' +
                     'placeholder="ic-settings" value="' + esc(d.icon || '') + '">' +
            '</label>' +
            '<label class="field">' +
              '<span class="field__label">Sort (Optional)</span>' +
              '<input class="input" type="number" data-ccfield="sort" placeholder="10" value="' +
                     esc(d.sort == null ? '' : String(d.sort)) + '">' +
              '<span class="field__hint">Lower sorts first.</span>' +
            '</label>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="modal__foot">' +
        '<button class="btn btn--ghost" data-close-modal>Cancel</button>' +
        '<button class="btn btn--primary" data-act="cc-save">' +
          (isNew ? 'Add category' : 'Save') + '</button>' +
      '</div>';
  }

  if (typeof RECORD_MODALS === 'object' && RECORD_MODALS) {
    RECORD_MODALS.customcat = customCatModal;
  }

  function openCustomCat(draft) {
    state.draftError = null;
    loadCatTree().then(function () {
      openRecordModal('customcat', draft || {}, { cls: 'modal--sm', focus: '#cc-name' });
    });
  }

  /* Field edits go onto the draft. Changing the parent redraws, because the bucket
     shown depends on it and a stale one would misstate what is about to be saved. */
  function onCatField(ev, redraw) {
    var t = ev.target;
    if (!t || !t.dataset || t.dataset.ccfield === undefined) return;
    if (typeof state === 'undefined' || state.modal !== 'customcat') return;
    state.draft[t.dataset.ccfield] = t.value;
    if (redraw && t.dataset.ccfield === 'parent_id' && typeof refreshModal === 'function') {
      refreshModal('cc-name');
    }
  }
  document.addEventListener('input', function (ev) { onCatField(ev, false); }, true);
  document.addEventListener('change', function (ev) { onCatField(ev, true); }, true);

  /* The server's message, dug out of the Error api() throws. A raw
     "PATCH /x -> 409 {...}" in a toast is not something anybody can act on. */
  function apiMessage(err) {
    var m = String((err && err.message) || '');
    var i = m.indexOf('{');
    if (i < 0) return m;
    try { return JSON.parse(m.slice(i)).detail || m; } catch (e) { return m; }
  }

  /* Pull the tree and items back into the app's stores, then redraw. Reuses the
     mappers hydrate uses, so a category added here looks exactly like one that
     arrived at boot. */
  function refreshCompanyCatalog() {
    return Promise.all([
      GET('/catalog/categories?company=true'),
      GET('/catalog/products?company=true'),
      loadCatTree()
    ]).then(function (r) {
      if (typeof COMPANY_DATA !== 'undefined') {
        fill(COMPANY_DATA.categories, r[0].map(function (c) {
          return { id: c.id, name: c.name, icon: c.icon };
        }));
        fill(COMPANY_DATA.products, r[1].map(mapCompanyProduct));
      }
      /* Re-baseline: these came FROM the server, so the mirror must not read them as
         a local change and push them straight back. */
      captureSnapshots();
      if (typeof render === 'function') render({ keepScroll: true });
    });
  }

  function deleteCustomCat(d) {
    var q = '/catalog/custom/categories/' + encodeURIComponent(d.id);
    return api('DELETE', q).then(function () {
      closeModal();
      return refreshCompanyCatalog().then(function () {
        toast('Category deleted', { variant: 'info',
          description: d.name + ' is no longer in the catalog.' });
      });
    }).catch(function (err) {
      var msg = apiMessage(err);
      /* The API refuses to cascade — a category still holding sub-categories or items
         has to say where they go. Offer the move rather than reporting a failure,
         because emptying it is exactly what the person would do next. */
      if (/still holds/i.test(msg)) {
        var target = window.prompt(msg + '\n\nMove them into which category id?', 'co-custom');
        if (!target) return;
        return api('DELETE', q + '?reassign=' + encodeURIComponent(target)).then(function () {
          closeModal();
          return refreshCompanyCatalog().then(function () {
            toast('Category deleted', { variant: 'info',
              description: 'Its contents moved to ' + target + '.' });
          });
        }).catch(function (e2) {
          toast('Could not delete that category', { variant: 'error', description: apiMessage(e2) });
        });
      }
      toast('Could not delete that category', { variant: 'error', description: msg });
    });
  }

  /* Save and delete carry their own action names, so the app's handleAction never
     sees them and there is nothing to intercept or race. */
  document.addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest &&
              ev.target.closest('[data-act="cc-save"], [data-act="cc-delete"]');
    if (!btn) return;
    ev.preventDefault();
    ev.stopPropagation();

    var d = state.draft || {};
    if (btn.dataset.act === 'cc-delete') { deleteCustomCat(d); return; }

    if (!String(d.name || '').trim()) {
      state.draftError = 'name';
      if (typeof refreshModal === 'function') refreshModal('cc-name');
      if (typeof announce === 'function') announce('A category needs a name.');
      return;
    }

    var isNew = !d.id;
    var body = {
      name: String(d.name).trim(),
      parent_id: d.parent_id || null,
      icon: String(d.icon || '').trim() || null,
      sort: (d.sort === '' || d.sort == null) ? null : Number(d.sort)
    };
    /* Only a new ROOT may declare a bucket. A child inherits, and the API refuses to
       be told otherwise — which is what stops labour being made discountable by
       filing it one level down. */
    if (isNew && !body.parent_id) body.kind = d.kind || 'parts';

    btn.disabled = true;
    var call = isNew
      ? api('POST', '/catalog/custom/categories', body)
      : api('PATCH', '/catalog/custom/categories/' + encodeURIComponent(d.id), body);

    call.then(function (saved) {
      closeModal();
      return refreshCompanyCatalog().then(function () {
        toast(isNew ? 'Category added' : 'Category saved', { variant: 'success',
          description: saved.name + ' · priced as ' + saved.kind + '.' });
      });
    }).catch(function (err) {
      btn.disabled = false;
      toast('Could not save that category', { variant: 'error', description: apiMessage(err) });
    });
  }, true);

  /* The Catalog page used to carry an "Add category" button here. It was withdrawn:
     the library header holds one control, the + that adds a part, matching the Portal.
     The category endpoints and the dialog below are untouched — only the way in from
     this page is gone, so nothing that exists is unreachable by the API. */

  /* ── Custom Part library ───────────────────────────────────────────────────
     The company catalog's own items, laid out the way the Portal lays them out: a
     picture, a brand and a model, a short description, a cost and a sell price, and
     the two flags that change what the line does on a proposal.

     Everything here attaches through seams that survive a rebuild of index.html —
     a modal registered on RECORD_MODALS, buttons injected after render, and popovers
     anchored to elements the page already draws. See the note above customCatModal.

     What the fields map to, since the labels and the columns do not share names:

         Brand Name          -> mfr        Short Description -> name
         Model #             -> sku        Sell Price        -> price (and msrp)
         Cost                -> cost       Recurring/Tax     -> their own columns

     Only Brand Name is required, matching the Portal. A part with no description is
     listed as "Brand Model" rather than as a blank row — see itemDisplayName. */

  /* ic() draws from the sprite in index.html, which has no pencil and no bin. These
     two are inline so the buttons that need them are not blank circles. The class is
     the sprite's own, so they take the same sizing as every other icon. */
  function cpSvg(path, cls) {
    return '<svg class="i ' + (cls || '') + '" viewBox="0 0 24 24" aria-hidden="true" ' +
           'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
           'stroke-linejoin="round">' + path + '</svg>';
  }
  function icPencil(cls) {
    return cpSvg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>', cls);
  }
  function icTrash(cls) {
    return cpSvg('<path d="M3 6h18"/><path d="M8 6V4h8v2"/>' +
                 '<path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/>', cls);
  }

  function isCompanyCatId(id) {
    if (!id) return false;
    if (findCat(catTree, id)) return true;
    /* The tree is fetched separately and may not have landed yet. COMPANY_DATA is
       filled by hydrate, so the three roots are known either way. */
    return typeof COMPANY_DATA !== 'undefined' &&
           COMPANY_DATA.categories.some(function (c) { return c.id === id; });
  }

  function itemDisplayName(d) {
    var desc = String(d.name || '').trim();
    if (desc) return desc;
    var parts = [String(d.mfr || '').trim(), String(d.sku || '').trim()];
    return parts.filter(Boolean).join(' ') || 'Custom part';
  }

  function money2(n) {
    return '$' + Number(n || 0).toLocaleString('en-US',
      { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  /* ── The dialog ────────────────────────────────────────────────────────────
     The Portal's field set exactly: a picture, Brand Name, Model #, Short
     Description, Cost, Sell Price, Recurring Service. Nothing else.

     Category is not asked for. The + that opens this sits inside a category, so the
     item is filed where it was added from — which is how the Portal behaves and why
     the picker was never needed. Availability, lead time, icon and notes keep their
     column defaults; they are set through the API when they are wanted.

     Cost and Sell Price are not plain number boxes. Each opens the same Fixed ($) /
     Dynamic % popover the product page uses, so a rule entered while creating an
     item means the same thing as one entered afterwards. */
  function customItemModal() {
    var d = state.draft || {};
    var isNew = !d.id;
    var err = state.draftError;

    /* `imgPreview` is a data URL held on the draft for a picture chosen but not yet
       uploaded — a new item has no id to upload against until it has been saved. */
    var art = d.imgPreview || d.image_url || '';

    return '<div class="modal__head">' +
        '<span class="modal__eyebrow">Custom part library</span>' +
        '<h2 class="modal__title" id="m-title">' +
          esc(isNew ? 'Add Custom Part' : itemDisplayName(d)) + '</h2>' +
        /* No Delete here. It collided with the close button in the corner, and the
           ⋮ menu on the product page already carries it — one way in, where the
           Portal puts it. */
        modalX() +
      '</div>' +
      '<div class="modal__body">' +
        '<div class="cpform">' +

          '<div class="cpform__top">' +
            '<label class="cpthumb" title="Choose a picture for this item">' +
              (art ? '<img src="' + esc(art) + '" alt="">'
                   : '<span class="cpthumb__empty">' + ic('ic-catalog', 'i--lg') + '</span>') +
              '<span class="cpthumb__edit">' + icPencil('i--xs') + '</span>' +
              '<input type="file" accept="image/*" id="ci-image" hidden>' +
            '</label>' +

            '<div class="cpform__ident">' +
              '<label class="field">' +
                '<span class="field__label">Brand Name <abbr title="Required">*</abbr></span>' +
                '<input class="input" id="ci-mfr" data-cifield="mfr" autocomplete="off" ' +
                       'placeholder="Riverside AV" value="' + esc(d.mfr || '') + '">' +
                (err === 'mfr' ? '<span class="field__error">A part needs a brand name.</span>' : '') +
              '</label>' +
              '<label class="field">' +
                '<span class="field__label">Model #</span>' +
                '<input class="input" id="ci-sku" data-cifield="sku" autocomplete="off" ' +
                       'placeholder="RK-9" value="' + esc(d.sku || '') + '">' +
              '</label>' +
            '</div>' +
          '</div>' +

          '<label class="field">' +
            '<span class="field__label">Short Description</span>' +
            '<input class="input" id="ci-name" data-cifield="name" autocomplete="off" ' +
                   'placeholder="1U vented rack shelf" value="' + esc(d.name || '') + '">' +
          '</label>' +

          '<div class="formgrid formgrid--2">' +
            priceField('cost', 'Cost', d) +
            priceField('sell', 'Sell Price', d) +
          '</div>' +

          '<div class="cpflags">' +
            '<label class="cpflag">' +
              '<input type="checkbox" data-ciflag="recurring_service"' +
                     (d.recurring_service ? ' checked' : '') + '>' +
              '<span>Recurring Service</span>' +
              '<button type="button" class="pd__info" data-act="ci-info" ' +
                      'data-tip="A recurring service is billed every period for the length of the ' +
                      'agreement rather than once on delivery." ' +
                      'aria-label="What is a recurring service?">' + ic('ic-info', 'i--xs') + '</button>' +
            '</label>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="modal__foot">' +
        '<button class="btn btn--ghost" data-close-modal>Cancel</button>' +
        '<button class="btn btn--primary" data-act="ci-save">' +
          (isNew ? 'Create Custom Part' : 'Save Changes') + '</button>' +
      '</div>';
  }

  /* One money field. Read-only on purpose: the value behind it may be a rule rather
     than an amount, and a box you can type a number into cannot say "40% over cost".
     Clicking it opens the popover, which is the one place either can be expressed. */
  function priceField(which, label, d) {
    var mode = d[which === 'sell' ? 'sell_mode' : 'cost_mode'];
    var value = d[which === 'sell' ? 'sell_value' : 'cost_value'];
    var flat = d[which === 'sell' ? 'price' : 'cost'];
    var text, cls;

    if (mode === 'percent' && value != null && value !== '') {
      text = Number(value) + '%' + (which === 'sell' ? ' over cost' : ' of MSRP');
      cls = 'cppricefield cppricefield--rule';
    } else if (flat != null && flat !== '' && !isNaN(Number(flat))) {
      text = money2(flat);
      cls = 'cppricefield';
    } else {
      text = '$';
      cls = 'cppricefield cppricefield--empty';
    }

    return '<div class="field">' +
      '<span class="field__label">' + esc(label) + '</span>' +
      '<button type="button" class="input ' + cls + '" data-act="ci-draftprice" ' +
              'data-which="' + which + '">' + esc(text) + '</button>' +
    '</div>';
  }

  if (typeof RECORD_MODALS === 'object' && RECORD_MODALS) {
    RECORD_MODALS.customitem = customItemModal;
  }

  function openCustomItem(draft) {
    state.draftError = null;
    loadCatTree().then(function () {
      var d = draft || {};
      if (!d.cat) d.cat = (catTree[0] || {}).id || 'co-custom';
      openRecordModal('customitem', d, { cls: 'modal--md', focus: '#ci-mfr' });
    });
  }

  /* Field edits land on the draft. Price and cost redraw so the live margin keeps
     up with what is being typed. */
  function onItemField(ev, redraw) {
    var t = ev.target;
    if (typeof state === 'undefined' || state.modal !== 'customitem') return;
    if (!t || !t.dataset) return;

    if (t.dataset.ciflag !== undefined) {
      state.draft[t.dataset.ciflag] = !!t.checked;
      return;
    }
    if (t.dataset.cifield === undefined) return;
    state.draft[t.dataset.cifield] = t.value;
    /* Nothing in this form redraws as you type any more — the live margin went with
       the fields that fed it, and a redraw that moves the caret for no visible gain
       is worse than no redraw at all. */
  }
  document.addEventListener('input', function (ev) { onItemField(ev, false); }, true);
  document.addEventListener('change', function (ev) { onItemField(ev, true); }, true);

  /* Picking a picture shows it straight away and holds the File on the draft. It is
     uploaded after the row is saved, because a new item has no id to upload against
     and inventing one here would put the two out of step if the save then failed. */
  document.addEventListener('change', function (ev) {
    var t = ev.target;
    if (!t || t.id !== 'ci-image' || !t.files || !t.files[0]) return;
    var file = t.files[0];
    if (file.size > 5 * 1024 * 1024) {
      toast('That image is too large', { variant: 'error',
        description: 'Pictures have to be under 5 MB.' });
      return;
    }
    var reader = new FileReader();
    reader.onload = function () {
      state.draft.imgFile = file;
      state.draft.imgPreview = reader.result;
      if (typeof refreshModal === 'function') refreshModal('#ci-mfr');
    };
    reader.readAsDataURL(file);
  }, true);

  function uploadItemImage(id, file) {
    var form = new FormData();
    form.append('file', file);
    /* Raw fetch rather than api(): that helper sets a JSON content type, and a
       multipart body needs the browser to set its own with the boundary in it. */
    return fetch(API_BASE + '/catalog/products/' + encodeURIComponent(id) + '/image',
                 { method: 'POST', body: form, cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) return r.text().then(function (t) { throw new Error(t); });
        return r.json();
      });
  }

  function deleteCustomItem(d) {
    return api('DELETE', '/catalog/products/' + encodeURIComponent(d.id)).then(function () {
      closeModal();
      return refreshCompanyCatalog().then(function () {
        /* The product page for a deleted item would render an empty shell, so the
           reader is taken back to the category it was in. */
        if (state.route === 'product' && state.product === d.id) {
          location.hash = '#/catalog?path=' + encodeURIComponent(d.cat || '');
        }
        toast('Item deleted', { variant: 'info',
          description: itemDisplayName(d) + ' is no longer in the catalog.' });
      });
    }).catch(function (err) {
      toast('Could not delete that item', { variant: 'error', description: apiMessage(err) });
    });
  }

  document.addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest &&
              ev.target.closest('[data-act="ci-save"], [data-act="ci-delete"], ' +
                                '[data-act="ci-info"], [data-act="ci-draftprice"]');
    if (!btn) return;
    ev.preventDefault();
    ev.stopPropagation();

    if (btn.dataset.act === 'ci-draftprice') {
      var which = btn.dataset.which;
      var modeKey = which === 'sell' ? 'sell_mode' : 'cost_mode';
      var valKey = which === 'sell' ? 'sell_value' : 'cost_value';
      var flatKey = which === 'sell' ? 'price' : 'cost';
      if (priceEditor && priceEditor.which === which) { closePriceEditor(); return; }

      openPriceEditor(which, btn, state.draft || {}, function (mode, value) {
        var d2 = state.draft;
        d2[modeKey] = mode;
        d2[valKey] = value;
        /* A fixed amount is also the number the row carries, so the field shows it
           back and the create call sends it. A percentage has no amount until the
           server resolves it against the other side. */
        if (mode === 'fixed') d2[flatKey] = value;
        if (typeof refreshModal === 'function') refreshModal('#ci-mfr');
      });
      return;
    }

    if (btn.dataset.act === 'ci-info') {
      toast(btn.textContent.trim() || 'About this option',
            { variant: 'info', description: btn.dataset.tip });
      return;
    }

    var d = state.draft || {};
    if (btn.dataset.act === 'ci-delete') { deleteCustomItem(d); return; }

    if (!String(d.mfr || '').trim()) {
      state.draftError = 'mfr';
      if (typeof refreshModal === 'function') refreshModal('#ci-mfr');
      if (typeof announce === 'function') announce('A part needs a brand name.');
      return;
    }

    var num = function (v) {
      if (v === '' || v == null) return null;
      var n = Number(v);
      return isNaN(n) ? null : n;
    };
    var price = num(d.price);
    var isNew = !d.id;
    var body = {
      cat: d.cat,
      name: itemDisplayName(d),
      mfr: String(d.mfr).trim(),
      sku: String(d.sku || '').trim(),
      price: price,
      /* MSRP tracks the sell price on a part we priced ourselves. It is the basis a
         percentage rule is measured against, so leaving it behind would make the
         grid and the product page disagree about the same item. */
      msrp: price,
      cost: num(d.cost),
      recurring_service: !!d.recurring_service,
      /* Whatever the two money fields were set to. Sent as null when unset, which is
         what tells the server to fall back to Settings › Catalog. */
      sell_mode: d.sell_mode || null,
      sell_value: num(d.sell_value),
      cost_mode: d.cost_mode || null,
      cost_value: num(d.cost_value),
    };
    /* `tax_exempt` is deliberately absent. The dialog no longer asks for it, and a
       PATCH that omitted it leaves the stored value alone — sending `false` here
       would quietly clear the flag on the nine imported items that carry it. */

    btn.disabled = true;
    var call = isNew
      ? api('POST', '/catalog/products', body)
      : api('PATCH', '/catalog/products/' + encodeURIComponent(d.id), body);

    call.then(function (saved) {
      /* The picture goes up second and is not allowed to fail the save. The row is
         already correct without it, and reporting "could not save" over a rejected
         image would send someone hunting for a problem in the fields. */
      if (!d.imgFile) return saved;
      return uploadItemImage(saved.id, d.imgFile).catch(function (err) {
        toast('Saved, but the picture did not upload', { variant: 'warning',
          description: apiMessage(err) });
        return saved;
      });
    }).then(function (saved) {
      closeModal();
      return refreshCompanyCatalog().then(function () {
        toast(isNew ? 'Custom part created' : 'Item saved', { variant: 'success',
          description: itemDisplayName(saved) + (saved.sku ? ' · ' + saved.sku : '') + '.' });
      });
    }).catch(function (err) {
      btn.disabled = false;
      toast('Could not save that item', { variant: 'error', description: apiMessage(err) });
    });
  }, true);

  /* Where the item a product page is showing came from, in our own store — the app's
     prod() may be answering from a live AV-iQ result or from a quoted snapshot, and
     neither of those is editable. */
  function companyProductById(id) {
    if (typeof COMPANY_DATA === 'undefined') return null;
    return COMPANY_DATA.products.find(function (p) { return p.id === id; }) || null;
  }

  /* ── Inline price editing ──────────────────────────────────────────────────
     "Edit Sell Price" and "Edit Cost" open the same popover against different
     columns: a Fixed amount in currency, or a Dynamic percentage. The percentage is
     stored as a rule rather than as the number it works out to, so a rate card that
     says "always 40% over cost" keeps saying that after the cost moves. */

  var priceEditor = null;          // the open popover, or null

  function closePriceEditor() {
    if (priceEditor && priceEditor.el && priceEditor.el.parentNode) {
      priceEditor.el.parentNode.removeChild(priceEditor.el);
    }
    priceEditor = null;
  }

  var PRICE_FIELDS = {
    sell: { title: 'Edit Sell Price', mode: 'sell_mode', value: 'sell_value',
            pct: 'Dynamic %', hint: 'A margin over cost.' },
    cost: { title: 'Edit Cost', mode: 'cost_mode', value: 'cost_value',
            pct: 'Dynamic %', hint: 'A percentage of MSRP.' },
  };

  /* `commit(mode, value, done)` is how the caller says where the answer goes: a
     PATCH from the product page, or a write onto state.draft from the dialog, where
     there is no row to PATCH yet. Everything else about the popover is identical,
     which is the point — the two entry points cannot drift. */
  function openPriceEditor(which, anchor, row, commit) {
    closePriceEditor();
    var spec = PRICE_FIELDS[which];
    var mode = row[spec.mode] || 'fixed';
    var value = row[spec.value];
    if (value == null) {
      /* Seed the box with what the item costs or sells for now, so Save with no
         other change is a no-op rather than a silent zero. */
      var pr = row.pricing || {};
      value = which === 'sell' ? (pr.sell != null ? pr.sell : row.price)
                               : (pr.cost != null ? pr.cost : row.cost);
      if (value === '' || value == null || isNaN(Number(value))) value = null;
    }

    var el = document.createElement('div');
    el.className = 'pricepop';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-label', spec.title);
    el.innerHTML =
      '<div class="pricepop__title">' + esc(spec.title) + '</div>' +
      '<div class="pricepop__modes">' +
        '<label><input type="radio" name="pp-mode" value="fixed"' +
          (mode === 'fixed' ? ' checked' : '') + '> Fixed ($)</label>' +
        '<label><input type="radio" name="pp-mode" value="percent"' +
          (mode === 'percent' ? ' checked' : '') + '> ' + esc(spec.pct) + '</label>' +
      '</div>' +
      '<input class="input pricepop__value" type="number" step="0.01" min="0" ' +
             'value="' + esc(value == null ? '' : String(value)) + '" ' +
             'aria-label="' + esc(spec.title) + ' value">' +
      '<p class="pricepop__hint">' + esc(spec.hint) + '</p>' +
      '<div class="pricepop__foot">' +
        '<button class="btn btn--sm btn--ghost" data-pp="cancel">Cancel</button>' +
        '<button class="btn btn--sm btn--primary" data-pp="save">Save</button>' +
      '</div>';

    document.body.appendChild(el);

    /* Positioned against the figure it edits, then nudged back inside the viewport —
       the sell price sits at the right edge of its card and would otherwise open
       half off-screen on a narrow window. */
    var r = anchor.getBoundingClientRect();
    var w = el.offsetWidth;
    var left = Math.min(r.left + window.scrollX, window.scrollX + document.documentElement.clientWidth - w - 12);
    el.style.left = Math.max(window.scrollX + 12, left) + 'px';
    el.style.top = (r.bottom + window.scrollY + 6) + 'px';

    priceEditor = { el: el, which: which, id: row.id, commit: commit };
    var box = el.querySelector('.pricepop__value');
    if (box) { box.focus(); box.select(); }
  }

  document.addEventListener('click', function (ev) {
    var hit = ev.target && ev.target.closest && ev.target.closest('[data-pp]');
    if (hit && priceEditor) {
      ev.preventDefault();
      ev.stopPropagation();
      if (hit.dataset.pp === 'cancel') { closePriceEditor(); return; }

      var el = priceEditor.el;
      var spec = PRICE_FIELDS[priceEditor.which];
      var mode = (el.querySelector('input[name="pp-mode"]:checked') || {}).value || 'fixed';
      var raw = (el.querySelector('.pricepop__value') || {}).value;
      var value = raw === '' || raw == null ? null : Number(raw);
      if (value == null || isNaN(value)) {
        if (typeof announce === 'function') announce('Enter an amount.');
        return;
      }

      if (priceEditor.commit) {
        var fn = priceEditor.commit;
        closePriceEditor();
        fn(mode, value);
        return;
      }

      var body = {};
      body[spec.mode] = mode;
      body[spec.value] = value;
      hit.disabled = true;
      api('PATCH', '/catalog/products/' + encodeURIComponent(priceEditor.id), body)
        .then(function (saved) {
          closePriceEditor();
          return refreshCompanyCatalog().then(function () {
            toast('Price updated', { variant: 'success',
              description: 'Sells for ' + money2((saved.pricing || {}).sell) +
                           ' at ' + money2((saved.pricing || {}).cost) + ' cost.' });
          });
        })
        .catch(function (err) {
          hit.disabled = false;
          toast('Could not update that price', { variant: 'error', description: apiMessage(err) });
        });
      return;
    }
    /* A click anywhere else closes it, the way every other popover on the page
       behaves. The open button is excluded or the toggle would immediately undo
       itself. */
    var t = ev.target;
    if (priceEditor && t && t.closest &&
        !t.closest('.pricepop') && !t.closest('[data-act^="ci-price-"]') &&
        !t.closest('[data-act="ci-draftprice"]')) {
      closePriceEditor();
    }
  }, true);

  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Escape' && priceEditor) { closePriceEditor(); }
  }, true);

  /* ── The ⋮ menu on a product page ──────────────────────────────────────────
     Clone, Delete, and the company-approved toggle the page already owns. The
     toggle is not reimplemented here — it is the same data-act the button beside it
     carries, so the two can never disagree about what approved means. */

  var itemMenu = null;

  function closeItemMenu() {
    if (itemMenu && itemMenu.parentNode) itemMenu.parentNode.removeChild(itemMenu);
    itemMenu = null;
  }

  function openItemMenu(anchor, row, approved) {
    closeItemMenu();
    var el = document.createElement('div');
    el.className = 'itemmenu';
    el.setAttribute('role', 'menu');
    el.innerHTML =
      '<button role="menuitem" data-im="edit">' + icPencil('i--xs') + 'Edit Item</button>' +
      '<button role="menuitem" data-im="clone">' + ic('ic-copy', 'i--xs') + 'Clone Item</button>' +
      '<button role="menuitem" data-im="approve">' + ic('ic-check-circle', 'i--xs') +
        (approved ? 'Remove Company Approved' : 'Set as Company Approved') + '</button>' +
      '<div class="itemmenu__sep" role="separator"></div>' +
      '<button role="menuitem" class="itemmenu__danger" data-im="delete">' +
        icTrash('i--xs') + 'Delete Item</button>';
    document.body.appendChild(el);

    var r = anchor.getBoundingClientRect();
    var w = el.offsetWidth;
    el.style.left = Math.max(window.scrollX + 12,
      r.right + window.scrollX - w) + 'px';
    el.style.top = (r.bottom + window.scrollY + 6) + 'px';

    itemMenu = el;
    itemMenu.__row = row;
    var first = el.querySelector('button');
    if (first) first.focus();
  }

  document.addEventListener('click', function (ev) {
    var hit = ev.target && ev.target.closest && ev.target.closest('[data-im]');
    if (hit && itemMenu) {
      ev.preventDefault();
      ev.stopPropagation();
      var row = itemMenu.__row || {};
      var what = hit.dataset.im;
      closeItemMenu();

      if (what === 'edit') {
        /* Read fresh from the API rather than from the in-memory row: the store
           carries the mapped shape, and cost and lead are not on it. Editing from a
           partial copy would blank whatever the form could not see. */
        api('GET', '/catalog/products/' + encodeURIComponent(row.id))
          .then(function (full) { openCustomItem(full); })
          .catch(function (err) {
            toast('Could not open that item', { variant: 'error', description: apiMessage(err) });
          });
        return;
      }

      if (what === 'approve') {
        /* Delegated to the page's own button rather than reimplemented: approval is
           held per brand in COMPANY_DATA, and a second implementation here would be
           a second answer to the same question. */
        var real = document.querySelector('[data-act="toggle-approved"]');
        if (real) real.click();
        return;
      }

      if (what === 'delete') {
        if (!window.confirm('Delete ' + itemDisplayName(row) + '?\n\n' +
                            'Proposals that already quote it keep their own copy of the ' +
                            'price and description, so their totals will not move.')) return;
        deleteCustomItem(row);
        return;
      }

      api('POST', '/catalog/products/' + encodeURIComponent(row.id) + '/clone')
        .then(function (copy) {
          return refreshCompanyCatalog().then(function () {
            toast('Item cloned', { variant: 'success',
              description: itemDisplayName(copy) + ' is ready to edit.' });
            location.hash = '#/product/' + copy.id;
          });
        })
        .catch(function (err) {
          toast('Could not clone that item', { variant: 'error', description: apiMessage(err) });
        });
      return;
    }
    var t2 = ev.target;
    if (itemMenu && t2 && t2.closest &&
        !t2.closest('.itemmenu') && !t2.closest('[data-act="ci-more"]')) {
      closeItemMenu();
    }
  }, true);

  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Escape' && itemMenu) closeItemMenu();
  }, true);

  /* ── Injected controls ─────────────────────────────────────────────────────
     After every render, because the page is regenerated by a build this file does
     not own. Each one checks for itself first so a re-render does not stack them. */
  function injectItemButtons() {
    try {
      if (!online || typeof state === 'undefined') return;

      if (state.route === 'catalog') {
        var head = document.querySelector('.cathead');
        var here = (state.path && state.path[state.path.length - 1]) || null;
        if (head && isCompanyCatId(here) && !head.querySelector('[data-act="ci-add"]')) {
          /* A round + rather than a labelled button — it sits beside the search box
             at the top of the library, where the Portal puts it. */
          var add = document.createElement('button');
          add.type = 'button';
          add.className = 'iconbtn cpadd';
          add.dataset.act = 'ci-add';
          add.setAttribute('aria-label', 'Add a custom part to this category');
          add.title = 'Add a custom part';
          add.innerHTML = ic('ic-plus', 'i--sm');
          add.addEventListener('click', function () { openCustomItem({ cat: here }); });
          head.appendChild(add);
        }
        paintCardImages();
        return;
      }

      if (state.route === 'product') {
        var row = companyProductById(state.product);
        if (!row) return;                       // AV-iQ item — not ours to edit
        injectProductControls(row);
      }
    } catch (e) { /* a missing button must never take the page down */ }
  }

  /* ── Dressing the listing ──────────────────────────────────────────────────
     The company catalog is drawn as plain tiles: an icon, a name, a price. The
     library the Portal shows carries more — the picture, what kind of thing it is,
     and the brand and model it is filed under. All three are already on the row, so
     they are added to the tile after render rather than by rewriting the template,
     which belongs to the generated build.

     The AV-iQ grid (`.pcard`) is handled too, because a cloned item keeps whatever
     picture it was cloned from and can be sitting in either listing. */

  var KIND_CHIP = { parts: 'Custom Part', labor: 'Labor', fees: 'Fee' };

  function chipFor(row) {
    var node = findCat(catTree, row.cat);
    return KIND_CHIP[(node && node.kind) || 'parts'] || 'Custom Part';
  }

  function companyIndex() {
    var byId = {};
    if (typeof COMPANY_DATA !== 'undefined') {
      COMPANY_DATA.products.forEach(function (p) { byId[p.id] = p; });
    }
    return byId;
  }

  function idFromHref(el) {
    var href = el && el.getAttribute && el.getAttribute('href');
    return href ? href.split('/').pop() : null;
  }

  function paintCardImages() {
    var byId = companyIndex();

    /* Tiles — the company listing. */
    Array.prototype.forEach.call(document.querySelectorAll('.tile'), function (tile) {
      var row = byId[idFromHref(tile)];
      if (!row || tile.dataset.cpDressed) return;
      tile.dataset.cpDressed = '1';

      var media = tile.querySelector('.tile__media');
      if (media && row.img) {
        media.innerHTML = '<img src="' + esc(row.img) + '" alt="" loading="lazy" class="cpimg">';
      }

      /* The chip goes above the name, and the brand and model below it — the order
         the Portal reads in: what it is, what it is called, who makes it. */
      var name = tile.querySelector('.tile__name');
      if (name && !tile.querySelector('.cpchip')) {
        var chip = document.createElement('span');
        chip.className = 'cpchip';
        chip.textContent = chipFor(row);
        name.parentNode.insertBefore(chip, name);
      }
      /* Brand and model become the title and the description drops to secondary,
         which is the Portal's hierarchy: you look for the part you know the model of.
         Only when there IS a brand line — otherwise the description would be dimmed
         with nothing above it. */
      var brand = [row.mfr, row.sku].filter(Boolean).join(' · ');
      if (name && brand && !tile.querySelector('.cpbrand')) {
        var b = document.createElement('span');
        b.className = 'cpbrand';
        b.textContent = brand;
        name.parentNode.insertBefore(b, name);
        tile.classList.add('cptile--branded');
      }
    });

    /* Cards — the AV-iQ grid, where a cloned company item can also appear. */
    Array.prototype.forEach.call(document.querySelectorAll('.pcard'), function (card) {
      var row = byId[idFromHref(card.querySelector('.pcard__name a'))];
      var media = card.querySelector('.pcard__media');
      if (!row || !row.img || !media || media.querySelector('img')) return;
      media.innerHTML = '<img src="' + esc(row.img) + '" alt="" loading="lazy" class="cpimg">';
    });

    /* "Search catalog" is the right label over the whole catalog and the wrong one
       over a single library. */
    var search = document.querySelector('.cathead input[type="search"], .cathead .input');
    if (search && search.placeholder && /catalog/i.test(search.placeholder)) {
      var here = (state.path && state.path[state.path.length - 1]) || null;
      var node = findCat(catTree, here);
      if (node) search.placeholder = 'Search ' + node.name;
    }
  }

  function injectProductControls(row) {
    /* ── The ⋮ menu on the page header ── */
    /* The standalone "Edit item" button was withdrawn; editing lives in the menu now,
       so the header carries the controls the Portal's does and nothing more. */
    var actions = document.querySelector('.pagehead__actions');

    /* The header already draws a "More actions" button wired to noop. Claiming it
       is better than adding a second ⋮ beside it. */
    var more = actions && actions.querySelector('[aria-label="More actions"]');
    if (more && more.dataset.act !== 'ci-more') {
      more.dataset.act = 'ci-more';
      more.addEventListener('click', function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        if (itemMenu) { closeItemMenu(); return; }
        var approve = document.querySelector('[data-act="toggle-approved"]');
        openItemMenu(more, row, approve && approve.getAttribute('aria-pressed') === 'true');
      });
    }

    /* ── The pencil on the product image ── */
    var stage = document.querySelector('.pdmedia__stage');
    if (stage && !stage.querySelector('.pdmedia__edit')) {
      var pencil = document.createElement('label');
      pencil.className = 'pdmedia__edit';
      pencil.title = 'Change this picture';
      pencil.innerHTML = icPencil('i--xs') +
        '<input type="file" accept="image/*" data-ci-img="' + esc(row.id) + '" hidden>';
      stage.appendChild(pencil);
    }

    /* ── Edit Sell Price / Edit Cost ── */
    addPriceButton('.pd__sell', 'sell', row);
    ensureCostFigure(row);
    addPriceButton('.pd__cost', 'cost', row);

    ensureFlagToggles(row);
  }

  /* Recurring Service and Tax Exempt, under Add to Proposal — where the Portal puts
     them. The Add dialog asks for Recurring Service only, so without this Tax Exempt
     would have no way in at all and the nine imported items carrying it could never
     be corrected. Both are facts about the item rather than about one quote, so they
     save immediately rather than waiting for a form. */
  var ITEM_FLAGS = [
    ['recurring_service', 'Recurring Service',
     'A recurring service is billed every period for the length of the agreement ' +
     'rather than once on delivery.'],
    ['tax_exempt', 'Tax Exempt',
     'This line is never taxed, whatever the tax rules on the proposal it lands in say.'],
  ];

  function ensureFlagToggles(row) {
    var anchor = document.querySelector('[data-act="add-to-order"], .pd__sell');
    var card = anchor && anchor.closest('.card__body');
    if (!card || card.querySelector('.cpflagrow')) return;

    var wrap = document.createElement('div');
    wrap.className = 'cpflagrow';
    wrap.innerHTML = ITEM_FLAGS.map(function (f) {
      return '<label class="cpflag">' +
        '<input type="checkbox" data-ci-flag="' + f[0] + '" ' +
               'data-id="' + esc(row.id) + '"' + (row[f[0]] ? ' checked' : '') + '>' +
        '<span>' + esc(f[1]) + '</span>' +
        '<button type="button" class="pd__info" data-act="ci-info" ' +
                'data-tip="' + esc(f[2]) + '" aria-label="What is ' + esc(f[1]) + '?">' +
          ic('ic-info', 'i--xs') + '</button>' +
      '</label>';
    }).join('');
    card.appendChild(wrap);
  }

  /* Saved on the spot. A checkbox that needed a separate Save would be the only
     control on this page that did. */
  document.addEventListener('change', function (ev) {
    var t = ev.target;
    if (!t || !t.dataset || t.dataset.ciFlag === undefined) return;
    var body = {};
    body[t.dataset.ciFlag] = !!t.checked;
    var was = !t.checked;
    api('PATCH', '/catalog/products/' + encodeURIComponent(t.dataset.id), body)
      .then(function () { return refreshCompanyCatalog(); })
      .catch(function (err) {
        t.checked = was;          // put the box back; the row did not change
        toast('Could not save that', { variant: 'error', description: apiMessage(err) });
      });
  }, true);

  /* The page shows cost inside the supplier card, and that card is only drawn when a
     distributor is mapped for the brand. A company part typically has none, so on
     exactly the items whose cost we are allowed to edit there was nothing to hang
     "Edit Cost" on. This puts the figure in the sell-price card instead, where it
     belongs anyway — sell and cost are the two halves of the same decision. */
  function ensureCostFigure(row) {
    if (document.querySelector('.pd__cost')) return;    // the supplier card drew one
    var sell = document.querySelector('.pd__sell');
    if (!sell) return;
    var figures = sell.parentNode;
    if (!figures) return;

    var line = document.createElement('div');
    line.className = 'pd__cost cpcost';
    line.innerHTML = '<span class="cpcost__label">Cost</span> ' +
                     '<span class="cpcost__v">' +
                     esc(row.cost == null ? '—' : money2(row.cost)) + '</span>';
    figures.appendChild(line);
  }

  function addPriceButton(selector, which, row) {
    var figure = document.querySelector(selector);
    if (!figure || figure.querySelector('[data-act^="ci-price-"]')) return;
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'pricebtn';
    b.dataset.act = 'ci-price-' + which;
    b.setAttribute('aria-label', PRICE_FIELDS[which].title);
    b.title = PRICE_FIELDS[which].title;
    b.innerHTML = icPencil('i--xs');
    b.addEventListener('click', function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      if (priceEditor && priceEditor.which === which) { closePriceEditor(); return; }
      /* Read the row fresh, so the popover opens on the rule that is stored rather
         than on whatever the mapped copy in memory happens to carry. */
      api('GET', '/catalog/products/' + encodeURIComponent(row.id))
        .then(function (full) { openPriceEditor(which, b, full); })
        .catch(function (err) {
          toast('Could not open that price', { variant: 'error', description: apiMessage(err) });
        });
    });
    figure.appendChild(b);
  }

  /* Uploading straight from the product page — no dialog, the row already exists. */
  document.addEventListener('change', function (ev) {
    var t = ev.target;
    if (!t || !t.dataset || t.dataset.ciImg === undefined || !t.files || !t.files[0]) return;
    var file = t.files[0];
    if (file.size > 5 * 1024 * 1024) {
      toast('That image is too large', { variant: 'error',
        description: 'Pictures have to be under 5 MB.' });
      return;
    }
    uploadItemImage(t.dataset.ciImg, file)
      .then(function () {
        return refreshCompanyCatalog().then(function () {
          toast('Picture updated', { variant: 'success' });
        });
      })
      .catch(function (err) {
        toast('Could not upload that picture', { variant: 'error', description: apiMessage(err) });
      });
  }, true);

  /* ── Styles ────────────────────────────────────────────────────────────────
     Injected rather than added to styles.css for the same reason the markup is
     built here: the stylesheet ships with the design build and is replaced with it.
     Every value is a design token, so this follows the theme rather than pinning
     its own colours. */
  (function injectStyles() {
    if (document.getElementById('cp-styles')) return;
    var css = document.createElement('style');
    css.id = 'cp-styles';
    /* Against the tokens tokens.css actually defines. An earlier pass invented names
       — --surface-1, --border, --text-2, --shadow-lg — none of which exist here, so
       every rule using one resolved to nothing: the menu had no background and its
       items sat directly on the page content. Each value below is a real token with
       a literal fallback, so a renamed token degrades to something legible instead
       of to transparent. */
    css.textContent = [
      /* ── the dialog ── */
      '.cpform{display:flex;flex-direction:column;gap:var(--space-4,16px)}',
      '.cpform__top{display:flex;gap:var(--space-4,16px);align-items:flex-start}',
      '.cpform__ident{flex:1 1 auto;min-width:0;display:flex;flex-direction:column;',
        'gap:var(--space-3,12px)}',
      '.cpthumb{position:relative;flex:0 0 auto;width:104px;height:104px;',
        'border-radius:var(--radius-md,8px);border:1px dashed var(--color-border-default,#d4d4d8);',
        'background:var(--color-bg-subtle,#fafafa);display:grid;place-items:center;',
        'cursor:pointer;overflow:hidden}',
      '.cpthumb:hover{border-color:var(--color-border-strong,#a1a1aa)}',
      '.cpthumb:focus-within{outline:2px solid var(--color-border-focus,#2563eb);outline-offset:2px}',
      '.cpthumb img{width:100%;height:100%;object-fit:contain}',
      '.cpthumb__empty{color:var(--color-text-tertiary,#71717a)}',
      '.cpthumb__edit{position:absolute;inset-block-start:4px;inset-inline-end:4px;',
        'width:24px;height:24px;border-radius:var(--radius-circle,50%);',
        'background:var(--color-bg-raised,#fff);border:1px solid var(--color-border-default,#d4d4d8);',
        'display:grid;place-items:center;color:var(--color-text-secondary,#52525b)}',
      /* The two money fields. They look like inputs because that is what they
         stand in for, but they are buttons — the value behind one may be a rule
         ("40% over cost") that no number box could hold. */
      '.cppricefield{display:flex;align-items:center;width:100%;text-align:start;',
        'cursor:pointer;font:inherit;color:var(--color-text-primary,#18181b)}',
      '.cppricefield:hover{border-color:var(--input-border-hover,',
        'var(--color-border-strong,#a1a1aa))}',
      '.cppricefield--empty{color:var(--input-placeholder,',
        'var(--color-text-placeholder,#a1a1aa))}',
      '.cppricefield--rule{color:var(--color-text-accent,',
        'var(--color-text-link,#2554d6));font-weight:var(--font-weight-semibold,600)}',
      '.cpflags{display:flex;flex-direction:column;gap:var(--space-2,8px)}',
      '.cpflag{display:flex;align-items:center;gap:var(--space-2,8px);cursor:pointer}',
      '.cpflagrow{display:flex;flex-wrap:wrap;gap:var(--space-4,16px);',
        'margin-block-start:var(--space-4,16px);padding-block-start:var(--space-3,12px);',
        'border-block-start:1px solid var(--color-border-divider,#e4e4e7)}',

      /* ── the round + on the library header ── */
      '.cpadd{flex:0 0 auto;align-self:center;margin-inline-start:var(--space-2,8px);',
        'width:36px;height:36px;border-radius:var(--radius-circle,50%);',
        'background:var(--color-action-primary-bg,#2563eb);',
        'color:var(--color-text-on-action,#fff);border:0;display:grid;place-items:center}',
      '.cpadd:hover{background:var(--color-action-primary-bg-hover,#1d4ed8)}',
      '.cpadd:focus-visible{outline:2px solid var(--color-border-focus,#2563eb);outline-offset:2px}',

      /* ── listing tiles ── */
      '.cpimg{width:100%;height:100%;object-fit:contain}',
      '.tile__media .cpimg{max-height:100%}',
      '.cpchip{align-self:flex-start;background:var(--chip-bg,#f4f4f5);',
        'color:var(--chip-fg,#52525b);border-radius:var(--chip-radius,4px);',
        'padding:0 var(--chip-padding-x,8px);font-size:var(--chip-typography-size,11px);',
        'line-height:1.8;margin-block-end:var(--space-1,4px)}',
      '.cpbrand{font-weight:var(--font-weight-semibold,600);',
        'color:var(--color-text-primary,#18181b);line-height:1.3}',
      '.cptile--branded .tile__name{font-weight:var(--font-weight-regular,400);',
        'color:var(--color-text-tertiary,#71717a);font-size:var(--text-caption-size,12px)}',

      /* ── the pencil on the product image ── */
      '.pdmedia__stage{position:relative}',
      '.pdmedia__edit{position:absolute;inset-block-start:var(--space-3,12px);',
        'inset-inline-end:var(--space-3,12px);width:32px;height:32px;',
        'border-radius:var(--radius-circle,50%);background:var(--color-bg-raised,#fff);',
        'border:1px solid var(--color-border-default,#d4d4d8);display:grid;',
        'place-items:center;cursor:pointer;color:var(--color-text-secondary,#52525b);',
        'box-shadow:var(--shadow-elevation-2,0 2px 6px rgba(0,0,0,.12))}',
      '.pdmedia__edit:hover{color:var(--color-text-primary,#18181b);',
        'border-color:var(--color-border-strong,#a1a1aa)}',

      /* ── the cost line and the two pencils beside the figures ── */
      '.cpcost{margin-block-start:var(--space-2,8px);',
        'color:var(--color-text-secondary,#52525b);font-size:var(--text-body-sm-size,13px)}',
      '.cpcost__label{color:var(--color-text-tertiary,#71717a)}',
      '.cpcost__v{font-variant-numeric:tabular-nums}',
      '.pricebtn{margin-inline-start:var(--space-2,8px);border:0;background:none;',
        'cursor:pointer;color:var(--color-text-tertiary,#71717a);vertical-align:middle;',
        'padding:2px;border-radius:var(--radius-sm,4px)}',
      '.pricebtn:hover{color:var(--color-text-primary,#18181b);',
        'background:var(--color-state-hover-bg,rgba(0,0,0,.05))}',

      /* ── the price popover ── */
      '.pricepop{position:absolute;z-index:var(--z-popover,60);width:264px;',
        'background:var(--color-bg-raised,#fff);',
        'border:1px solid var(--color-border-default,#d4d4d8);',
        'border-radius:var(--radius-lg,12px);',
        'box-shadow:var(--shadow-elevation-4,0 12px 32px rgba(0,0,0,.18));',
        'padding:var(--space-4,16px);display:flex;flex-direction:column;',
        'gap:var(--space-3,12px)}',
      '.pricepop__title{font-weight:var(--font-weight-semibold,600);',
        'color:var(--color-text-primary,#18181b)}',
      '.pricepop__modes{display:flex;gap:var(--space-4,16px)}',
      '.pricepop__modes label{display:flex;align-items:center;gap:var(--space-2,8px);',
        'cursor:pointer;color:var(--color-text-primary,#18181b);',
        'font-size:var(--text-body-sm-size,13px)}',
      '.pricepop__hint{margin:0;color:var(--color-text-tertiary,#71717a);',
        'font-size:var(--text-caption-size,12px)}',
      '.pricepop__foot{display:flex;justify-content:flex-end;gap:var(--space-2,8px)}',

      /* ── the ⋮ menu ──
         An opaque panel of its own: its own background, its own border, its own
         shadow, and a stacking context above the page. This is the isolation the
         invented tokens cost it. */
      '.itemmenu{position:absolute;z-index:var(--z-dropdown,50);',
        'min-width:var(--menu-min-width,232px);',
        'background:var(--menu-bg,var(--color-bg-raised,#fff));',
        'border:1px solid var(--menu-border,var(--color-border-default,#d4d4d8));',
        'border-radius:var(--menu-radius,var(--radius-lg,12px));',
        'box-shadow:var(--menu-shadow,var(--shadow-elevation-4,0 12px 32px rgba(0,0,0,.18)));',
        'padding:var(--menu-padding,6px);display:flex;flex-direction:column;',
        'overflow:hidden}',
      '.itemmenu button{display:flex;align-items:center;gap:var(--menu-item-gap,10px);',
        'width:100%;min-height:var(--menu-item-height,36px);',
        'padding:0 var(--menu-item-padding-x,10px);border:0;background:none;',
        'cursor:pointer;text-align:start;white-space:nowrap;',
        'color:var(--menu-item-fg,var(--color-text-primary,#18181b));',
        'font-size:var(--menu-item-typography-size,14px);',
        'font-family:inherit;border-radius:var(--menu-item-radius,6px)}',
      '.itemmenu button:hover{background:var(--menu-item-bg-hover,',
        'var(--color-state-hover-bg,rgba(0,0,0,.05)))}',
      '.itemmenu button:focus-visible{outline:2px solid var(--color-border-focus,#2563eb);',
        'outline-offset:-2px}',
      '.itemmenu button .i{flex:0 0 auto;color:var(--color-text-tertiary,#71717a)}',
      '.itemmenu__sep{height:1px;margin:var(--space-1,4px) 0;',
        'background:var(--menu-separator,var(--color-border-divider,#e4e4e7))}',
      '.itemmenu button.itemmenu__danger,.itemmenu button.itemmenu__danger .i{',
        /* --color-action-danger-fg is the colour of text ON a red fill, which is
           white. The token for red TEXT is --color-text-error. */
        'color:var(--color-text-error,#dc2626)}',
      '.itemmenu button.itemmenu__danger:hover{',
        'background:var(--color-surface-error-subtle,#fef2f2)}',
    ].join('');
    document.head.appendChild(css);
  })();

  /* ── Clients: Person or Company ────────────────────────────────────────────
     The build asks for a person and nothing else. Its save path writes
     `kind: 'person'` as a literal and its validation demands a first name whatever
     the record is, so a company could be typed into the optional "Company Name" line
     but never actually BE a company — which is why `clients.kind` had one value in
     it for every row in the table.

     This replaces the dialog and its save. Two kinds, exactly one of them true of any
     record, and the required fields follow the choice:

         person   first name  + email + phone      (company optional: who they buy for)
         company  company name + email + phone     (contact name optional: who to ask for)

     The same rule is enforced server-side in schemas.missing_client_fields, so a
     record that gets past this cannot get past the API.

     Registered on RECORD_MODALS by BARE NAME — a top-level `const` never becomes a
     property of window, so `window.RECORD_MODALS` is undefined and a guard on it
     passes silently. See ONBOARDING §9. */

  var CLIENT_KINDS = [['person', 'Person'], ['company', 'Company']];

  function clientKind(d) {
    return (d && d.kind) === 'company' ? 'company' : 'person';
  }

  /* What a record is called once it knows what it is. The build's clientName() always
     prefers first+last, so a company reads as its contact — fine on a person, wrong
     on the title of a company's own dialog. */
  function clientTitle(d) {
    var person = [d.first, d.last].map(function (x) { return String(x || '').trim(); })
                                  .filter(Boolean).join(' ');
    var company = String(d.company || '').trim();
    if (clientKind(d) === 'company') return company || person || 'New client';
    return person || company || 'New client';
  }

  function clientModalPortal() {
    var d = state.draft || {};
    var isNew = !d.id;
    var kind = clientKind(d);
    var isCo = kind === 'company';

    var radios = CLIENT_KINDS.map(function (k) {
      return '<label class="ckind__opt">' +
        '<input type="radio" name="client-kind" value="' + k[0] + '" ' +
               'data-clientkind' + (k[0] === kind ? ' checked' : '') + '>' +
        '<span>' + k[1] + '</span>' +
      '</label>';
    }).join('');

    /* Required moves with the kind. A star on a field the server will not insist on
       is a lie, and the reverse is worse — a form that lets you save and then fails. */
    var req = ' <abbr title="Required">*</abbr>';
    var firstLabel = 'First Name' + (isCo ? '' : req);
    var companyLabel = isCo ? 'Company Name' + req : 'Company Name (Optional)';

    return '<div class="modal__head modal__head--center">' +
        '<span class="modal__eyebrow">' + (isNew ? 'New client' : 'Edit client') + '</span>' +
        '<h2 class="modal__title" id="m-title">' + esc(clientTitle(d)) + '</h2>' +
        (isNew ? '' :
          '<button class="modal__remove" data-act="remove-client">Remove from Proposal</button>') +
        modalX() +
      '</div>' +
      '<div class="modal__body">' +
        '<div class="formgrid">' +

          '<div class="ckind" role="radiogroup" aria-label="Is this client a person or a company?">' +
            radios +
          '</div>' +

          /* Company first when the record IS a company: it is the name the proposal
             is addressed to, so it reads before the contact rather than under them. */
          (isCo ? clientField('company', companyLabel, d, 'cf-company',
                              'A company name is required.') : '') +

          '<div class="formgrid formgrid--2">' +
            clientField('first', firstLabel, d, 'cf-first', 'A first name is required.') +
            clientField('last', 'Last Name' + (isCo ? '' : ' (Optional)'), d) +
          '</div>' +

          (isCo ? '' : clientField('company', companyLabel, d)) +

          '<div class="formgrid formgrid--2">' +
            clientField('email', 'Email' + req, d, 'cf-email', 'An email address is required.',
                        'email') +
            clientField('phone', 'Phone Number' + req, d, 'cf-phone', 'A phone number is required.',
                        'tel') +
          '</div>' +

          clientField('ccProposals', 'Additional Recipients (Proposals)', d) +
          clientField('ccInvoices', 'Additional Recipients (Invoices & Payment Requests)', d) +
        '</div>' +
      '</div>' +
      '<div class="modal__foot">' +
        '<button class="btn btn--ghost" data-close-modal>Cancel</button>' +
        '<button class="btn btn--primary" data-act="save-client">Save</button>' +
      '</div>';
  }

  /* `data-draft` is the build's own binding, so these write to state.draft through
     the listener that already exists and nothing here has to track typing. */
  function clientField(key, label, d, id, error, type) {
    return '<label class="field">' +
      '<span class="field__label">' + label + '</span>' +
      '<input class="input" type="' + (type || 'text') + '" data-draft="' + key + '" ' +
             (id ? 'id="' + id + '" ' : '') +
             'value="' + esc(d[key] || '') + '">' +
      (error
        ? '<span class="field__error"' + (state.draftError === key ? '' : ' hidden') + '>' +
            esc(error) + '</span>'
        : '') +
    '</label>';
  }

  if (typeof RECORD_MODALS === 'object' && RECORD_MODALS && RECORD_MODALS.client) {
    RECORD_MODALS.client = clientModalPortal;
  }

  /* The build's change handler only reads `data-draft` off a SELECT, so the radios
     need their own. Redrawing is the point: the required markers and the field order
     both depend on which one is chosen. */
  document.addEventListener('change', function (ev) {
    var t = ev.target;
    if (!t || !t.dataset || t.dataset.clientkind === undefined) return;
    if (typeof state === 'undefined' || state.modal !== 'client') return;
    state.draft.kind = t.value;
    state.draftError = null;
    if (typeof refreshModal === 'function') {
      refreshModal(t.value === 'company' ? '#cf-company' : '#cf-first');
    }
  }, true);

  /* Save, taken over from the build.

     Intercepted rather than extended because the two things that have to change are
     both inside its handler: the hardcoded `kind`, and a first-name check that a
     company cannot satisfy. Capture phase with propagation stopped, so its version
     never runs and there is only ever one save. */
  document.addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest && ev.target.closest('[data-act="save-client"]');
    if (!btn) return;
    if (typeof state === 'undefined' || state.modal !== 'client') return;
    ev.preventDefault();
    ev.stopPropagation();

    var d = state.draft;
    var kind = clientKind(d);
    var val = function (k) { return String(d[k] || '').trim(); };

    var fail = function (field, msg) {
      state.draftError = field;
      if (typeof refreshModal === 'function') refreshModal('#cf-' + field);
      if (typeof announce === 'function') announce(msg);
    };
    if (kind === 'company' && !val('company')) {
      return fail('company', 'A company name is required.');
    }
    if (kind === 'person' && !val('first')) {
      return fail('first', 'A first name is required.');
    }
    /* A proposal is something you SEND. A client with no way to be reached is one you
       cannot finish the job for — and the server enforces the same rule, so leaving
       these out here would only move the failure somewhere with no field to point at. */
    if (!val('email')) return fail('email', 'An email address is required.');
    if (!val('phone')) return fail('phone', 'A phone number is required.');

    var isNew = !d.id;
    if (isNew) d.id = 'c' + (CLIENTS.length + 1) + '-' + CLIENTS.length;
    var clean = {
      id: d.id, kind: kind,
      first: val('first'), last: val('last'), company: val('company'),
      email: val('email'), phone: val('phone'),
      ccProposals: val('ccProposals'), ccInvoices: val('ccInvoices'),
    };
    var i = CLIENTS.findIndex(function (c) { return c.id === d.id; });
    if (i > -1) CLIENTS[i] = clean; else CLIENTS.push(clean);

    /* Saving a client is also choosing it — that is why the dialog was opened.
       Changing client invalidates the location, which belongs to the old one. */
    try {
      var np = openDraft();
      if (np && np.client !== clean.id) {
        np.client = clean.id;
        np.location = (clientLocations(clean.id)[0] || {}).id || null;
        logNewProposal('Client Assigned', clientTitle(clean), 'link');
      } else if (np && !isNew) {
        logNewProposal('Client Details Edited', clientTitle(clean), 'link');
      }
    } catch (e) { /* opened from somewhere with no proposal in hand */ }

    closeModal();
    render({ keepScroll: true });
    toast(isNew ? 'Client added' : 'Client saved', { description: clientTitle(clean) });
  }, true);

  (function injectClientStyles() {
    if (document.getElementById('ck-styles')) return;
    var css = document.createElement('style');
    css.id = 'ck-styles';
    css.textContent = [
      '.ckind{display:flex;justify-content:center;gap:var(--space-6,24px);',
        'margin-block-end:var(--space-2,8px)}',
      '.ckind__opt{display:flex;align-items:center;gap:var(--space-2,8px);cursor:pointer;',
        'color:var(--color-text-primary,#18181b)}',
      '.modal__head--center .modal__remove{display:block;margin:var(--space-1,4px) auto 0}',
    ].join('');
    document.head.appendChild(css);
  })();

  /* ── Removing the client from a proposal ───────────────────────────────────
     "Remove from Proposal" existed, but only inside the Edit Client dialog — and
     that dialog is reached through a small `ic-doc` icon in the corner of the client
     card. Clicking the CARD, which is the whole rest of its surface and what anyone
     actually presses, opens the picker instead. So the way to take a client off a
     proposal was behind a document icon nobody would read as "edit", and the dialog
     you land in offered no way to do it at all.

     Two changes, both aimed at the same thing:

       · the picker carries Remove from Proposal too, so it is on whichever of the
         two dialogs you end up in;
       · the card's edit icon becomes a pencil and says "Edit client", so the other
         route to it is legible.

     Neither reimplements the removal. Both use the build's own `remove-client`
     action, which takes the client off THIS proposal and leaves the client record
     alone — one behaviour, one place it is defined. */

  function clientPickModalPortal() {
    var d = state.draft || {};
    var q = String(d.q || '').trim().toLowerCase();
    var assigned = null;
    try { assigned = openDraft().client; } catch (e) {}

    var rows = CLIENTS.filter(function (c) {
      if (!q) return true;
      return (clientTitle(c) + ' ' + (c.company || '') + ' ' + (c.email || ''))
        .toLowerCase().indexOf(q) > -1;
    });

    var list = rows.length
      ? '<ul class="picklist" id="client-list">' + rows.map(function (c) {
          var sub = [c.company || '', c.email || '',
                     (clientLocations(c.id)[0] || {}).city || ''].filter(Boolean).join(' · ');
          return '<li><button class="picklist__btn" data-pickclient="' + esc(c.id) + '" ' +
                 'aria-current="' + (assigned === c.id) + '">' +
            '<span class="picklist__name">' + esc(clientTitle(c)) + '</span>' +
            '<span class="picklist__sub">' + esc(sub) + '</span>' +
          '</button></li>';
        }).join('') + '</ul>'
      : '<p class="dim">No client matches “' + esc(d.q || '') + '”.</p>';

    return '<div class="modal__head">' +
        '<h2 class="modal__title" id="m-title">Select a client</h2>' +
        modalX() +
      '</div>' +
      '<div class="modal__body">' +
        '<div class="searchbox" style="flex:1 1 auto;margin-block-end:var(--space-4)">' +
          '<label class="sr-only" for="client-search">Search clients</label>' +
          ic('ic-search') +
          '<input class="input" id="client-search" type="search" placeholder="Search clients" ' +
                 'value="' + esc(d.q || '') + '" data-clientsearch autocomplete="off">' +
        '</div>' +
        list +
      '</div>' +
      '<div class="modal__foot" style="justify-content:space-between">' +
        '<button class="btn btn--secondary" data-act="new-client">' + ic('ic-plus') +
          'Add new client</button>' +
        '<span class="pickfoot">' +
          /* Only when there is something to remove. On a proposal with no client yet
             it would be a control that does nothing. */
          (assigned
            ? '<button class="modal__remove" data-act="remove-client">Remove from Proposal</button>'
            : '') +
          '<button class="btn btn--secondary" data-close-modal>Cancel</button>' +
        '</span>' +
      '</div>';
  }

  if (typeof RECORD_MODALS === 'object' && RECORD_MODALS && RECORD_MODALS.clientpick) {
    RECORD_MODALS.clientpick = clientPickModalPortal;
  }

  /* The card's edit affordance. `ic-doc` reads as "document", not "edit", which is
     most of why the dialog behind it went unfound. */
  function relabelClientEdit() {
    try {
      if (typeof state === 'undefined' || state.route !== 'proposal') return;
      var btn = document.querySelector('[data-act="edit-client"]');
      if (!btn || btn.dataset.cpRelabelled) return;
      btn.dataset.cpRelabelled = '1';
      btn.innerHTML = icPencil('i--xs');
      btn.title = 'Edit client details, or remove the client from this proposal';
    } catch (e) { /* a missing icon must never take the page down */ }
  }

  (function pickfootStyles() {
    if (document.getElementById('cpick-styles')) return;
    var css = document.createElement('style');
    css.id = 'cpick-styles';
    css.textContent =
      '.pickfoot{display:flex;align-items:center;gap:var(--space-4,16px)}';
    document.head.appendChild(css);
  })();

  /* ── Hook imageUrl() so product images come through this origin ───────────── */
  /* The app has its OWN AV-iQ client and builds cdn-images.av-iq.com URLs directly,
     which is where the browser meets that CDN's broken certificate chain — it sends
     its leaf twice instead of leaf + intermediate, so every product image fails with
     ERR_CERT_AUTHORITY_INVALID unless the browser happens to have the DigiCert
     intermediate cached. /aviq/image does the handshake server-side, where the
     missing intermediate is supplied and verification genuinely succeeds.

     Wrapped rather than edited into the page: imageUrl() is a top-level function, so
     the app's own call sites pick this up, and the design source stays untouched.
     Falls through to the original whenever the backend is not answering, so a
     standalone prototype still points at the CDN. */
  var AVIQ_IMAGE_HOST = /^https?:\/\/([^/]*\.)?av-iq\.com(?::\d+)?\//i;

  if (typeof window.imageUrl === 'function') {
    var origImageUrl = window.imageUrl;
    window.imageUrl = function () {
      var src = origImageUrl.apply(this, arguments);
      if (!online || !src || /^data:/i.test(src)) return src;
      var absolute = src.indexOf('//') === 0 ? 'https:' + src : src;
      if (!AVIQ_IMAGE_HOST.test(absolute)) return src;
      return API_BASE + '/aviq/image?src=' + encodeURIComponent(absolute);
    };
  }

  /* ── Hook openRecordModal() so History opens on a fully-priced list ───────── */
  /* /full sends a LIGHT snapshot list at boot — ids, stamps and the value each one
     carried, but no pricing, because totalling every snapshot of every proposal to
     print numbers nobody has asked to see would make signing in slow. The timeline
     is the one place those numbers are read, so opening it is where they are
     fetched. The light list renders immediately and fills in. */
  if (typeof window.openRecordModal === 'function') {
    var origOpenRecordModal = window.openRecordModal;
    window.openRecordModal = function (kind) {
      var out = origOpenRecordModal.apply(this, arguments);
      if (kind === 'history') {
        var id = openProposalId();
        if (id != null) { ensureSeedSnapshots(id); attachSnapshots(id); }
        refreshOpenVersions();
      }
      return out;
    };
  }

  /* ── REAL SIGN-IN ──────────────────────────────────────────────────────────
     The build's own submitAuth() accepts any password — it says so in a comment,
     because there was no backend behind the file. There is now: /auth/login checks
     the password against the users table and answers with a bearer token, and every
     change this app records is attributed to whoever that token belongs to.

     Replaced rather than wrapped: the original signs a person in as a side effect of
     validating a form, so there is no point after it runs at which a failed password
     could still refuse entry. */
  function currentPerms() { return authPerms; }
  var authPerms = {};
  var authGroup = '';

  function applyIdentity(data) {
    authPerms = data.perms || {};
    authGroup = data.group || '';
    var u = data.user || {};
    /* Into the app's own directory, so the topbar avatar, the Users table and the
       "(you)" marker all point at one record rather than two. */
    var row = null;
    try { row = (typeof findUser === 'function') ? findUser(String(u.email || '').toLowerCase()) : null; }
    catch (e) {}
    if (!row) {
      row = { n: u.name, e: u.email, r: u.role, s: u.status, last: u.last || 'Just now',
              props: u.props || 0, av: u.avatar || '' };
      if (typeof USERS !== 'undefined') USERS.push(row);
    } else {
      row.n = u.name; row.r = u.role; row.s = u.status; row.last = u.last || 'Just now';
    }
    if (typeof session !== 'undefined') session.user = row;
    if (typeof storeSession === 'function') storeSession(row);
    return row;
  }

  if (typeof window.submitAuth === 'function') {
    var origSubmitAuth = window.submitAuth;
    window.submitAuth = function () {
      var emailEl = document.getElementById('auth-email');
      var passEl = document.getElementById('auth-password');
      if (!emailEl || !passEl || !online0()) return origSubmitAuth.apply(this, arguments);

      var email = (emailEl.value || '').trim().toLowerCase();
      var password = passEl.value || '';
      var nameEl = document.getElementById('auth-name');   // present on Create account
      var errs = {};
      if (!email) errs.email = 'Enter your email address.';
      if (!password) errs.password = 'Enter your password.';
      if (nameEl && !nameEl.value.trim()) errs.name = 'Enter your full name.';
      if (Object.keys(errs).length && typeof showAuthErrors === 'function') return showAuthErrors(errs);

      var btn = document.querySelector('#auth button[type="submit"]');
      if (btn) { btn.disabled = true; }
      return api('POST', '/auth/login',
                 { email: email, password: password, name: nameEl ? nameEl.value.trim() : null })
        .then(function (data) {
          setAuthToken(data.token);
          sessionLost = false;
          var row = applyIdentity(data);
          if (typeof enterApp === 'function') enterApp();
          if (typeof toast === 'function') toast('Signed in as ' + row.n, { description: authGroup + ' group' });
        })
        .catch(function (err) {
          if (btn) btn.disabled = false;
          /* One message for a wrong password and an unknown address, because the
             server deliberately does not tell them apart. Only reachable with
             ESTIMATES_AUTH_REQUIRED on — with it off the server accepts any password
             for a known address and creates an account for an unknown one. */
          var msg = /40[13]/.test(err.message)
            ? 'That email and password do not match.'
            : 'Could not reach the sign-in service.';
          if (typeof showAuthErrors === 'function') showAuthErrors({ password: msg });
        });
    };
  }

  /* Is a backend there at all? Sign-in must not become impossible just because the
     server is down — with nothing answering, the build's own offline behaviour is
     still the right one. */
  var reachable = null;
  function online0() { return reachable !== false; }
  GET('/health').then(function () { reachable = true; }).catch(function () { reachable = false; });

  /* Signing out has to end the session on the server too, or the token stays valid
     for its full lifetime in whatever else holds a copy. */
  if (typeof window.signOut === 'function') {
    var origSignOut = window.signOut;
    window.signOut = function () {
      if (authToken() && !sessionLost) { api('POST', '/auth/logout').catch(function () {}); }
      setAuthToken('');
      online = false; booting = true;
      versions = {}; seeded = {}; injectedVersions = {};
      return origSignOut.apply(this, arguments);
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
    versions: function (id) { return id == null ? versions : (versions[id] || []); },
    // Snapshot plumbing, for checking from the console what Revert has to work with.
    snapshots: function (id) {
      var rec = (typeof PROPOSAL_RECORDS !== 'undefined') ? PROPOSAL_RECORDS.get(id) : null;
      if (!rec || !rec.history) return null;
      return { entries: rec.history.length,
               withSnap: rec.history.filter(function (e) { return !!e.snap; }).length,
               injected: rec.history.filter(function (e) { return !!e.__v; }).length };
    },
    attach: attachSnapshots,
    // What the mirror would actually PUT — snapshots stripped. For checking that
    // the wire stays small while memory carries the revisions.
    payload: proposalPayload,
    // Bumped whenever this file gains a feature, so "is the browser running the
    // copy on disk?" is one console read rather than an afternoon.
    build: 'client-remove',
    openCategory: function (draft) { return openCustomCat(draft || {}); },
    openItem: function (draft) { return openCustomItem(draft || {}); },
    status: function () { return { online: online, booting: booting, restoring: restoring }; }
  };
})();
