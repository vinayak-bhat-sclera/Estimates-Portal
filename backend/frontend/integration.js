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
  function actingEmail() {
    try { return (typeof session !== 'undefined' && session.user && session.user.e) || ''; }
    catch (e) { return ''; }
  }

  function api(method, path, body) {
    var headers = { 'Accept': 'application/json' };
    var email = actingEmail();
    if (email) headers['X-User-Email'] = email;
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
      if (!res.ok) return res.text().then(function (t) { throw new Error(method + ' ' + path + ' → ' + res.status + ' ' + t); });
      if (res.status === 204) return null;
      var ct = res.headers.get('content-type') || '';
      return ct.indexOf('application/json') >= 0 ? res.json() : res.text();
    });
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

      versions = {};
      proposals.forEach(function (d) { versions[d.id] = d.versions || []; });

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
      window.__ESTIMATES_VERSIONS__ = VERSION_SEAM;
      /* Before the first render, so no Revert button is ever drawn dead. */
      seeded = {}; injectedVersions = {};
      if (typeof PROPOSALS !== 'undefined') PROPOSALS.forEach(function (p) { ensureSeedSnapshots(p.id); });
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

      (list || []).forEach(function (v) {
        if (!v || !v.record) return;
        var snap = { rec: v.record, status: v.status || null };
        var owner = null;
        for (var i = 0; i < rec.history.length; i++) {
          var e = rec.history[i];
          if (!e.__v && (e.at || e.on) === v.at) { owner = e; break; }
        }
        if (owner) { owner.snap = snap; return; }
        if (mine[v.id]) return;
        mine[v.id] = true; added++;
        rec.history.push({ event: v.label, who: v.actor, at: v.at,
                           doc: false, restore: true, snap: snap, __v: v.id });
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

  /* ── Hook render() so any store change is persisted ───────────────────────── */
  if (typeof window.render === 'function') {
    var origRender = window.render;
    window.render = function () {
      var out = origRender.apply(this, arguments);
      scheduleMirror();
      return out;
    };
  }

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
    status: function () { return { online: online, booting: booting, restoring: restoring }; }
  };
})();
