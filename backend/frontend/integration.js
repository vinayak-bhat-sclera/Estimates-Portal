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
      injectCatalogButton();
      injectItemButtons();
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

  /* The button, injected after every render rather than templated into the page —
     the page is regenerated by a build this file does not own. */
  function injectCatalogButton() {
    try {
      if (!online || typeof state === 'undefined' || state.route !== 'catalog') return;
      var head = document.querySelector('.cathead');
      if (!head || head.querySelector('[data-act="cc-add"]')) return;

      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn--sm btn--secondary';
      btn.dataset.act = 'cc-add';
      btn.style.cssText = 'flex:0 0 auto;margin-inline-start:var(--space-3);align-self:center';
      btn.textContent = 'Add category';
      btn.title = 'Add a category to the company catalog';
      btn.addEventListener('click', function () {
        /* Pre-select whichever company category is open, so adding a tier from inside
           Labor lands under Labor rather than at the top level. */
        var here = (state.path && state.path[0]) || null;
        openCustomCat(here && findCat(catTree, here) ? { parent_id: here } : {});
      });
      head.appendChild(btn);
    } catch (e) { /* a missing button must never take the page down */ }
  }

  /* ── Items in the company catalog ─────────────────────────────────────────
     Adding a category was only half of it: a category with nothing in it is not a
     catalog. This is the other half — create, edit and delete the ITEMS that sit in
     Custom Parts, Labor, Fees and any tier beneath them.

     The fields are the ones the catalog itself shows. A card in the grid reads name
     and MSRP; the product page reads manufacturer, SKU, description, MSRP, sell
     price and profit. So the form asks for exactly those, and cost is in it because
     it is where the profit percentage on that page comes from — an item saved
     without one reports 28.5% margin off a default ratio rather than the truth.

     AV-iQ items are never editable here. They are fetched live and not ours; the
     buttons only appear on company categories and company products. */

  var STOCK_STATES = [['in', 'In stock'], ['low', 'Low stock'],
                      ['out', 'Out of stock'], ['disc', 'Discontinued']];

  function isCompanyCatId(id) {
    if (!id) return false;
    if (findCat(catTree, id)) return true;
    /* The tree is fetched separately and may not have landed yet. COMPANY_DATA is
       filled by hydrate, so the three roots are known either way. */
    return typeof COMPANY_DATA !== 'undefined' &&
           COMPANY_DATA.categories.some(function (c) { return c.id === id; });
  }

  /* The dialog. One shape for create and edit — the difference is whether there is
     an id, which decides the title, the verb and whether Delete is offered. */
  function customItemModal() {
    var d = state.draft || {};
    var isNew = !d.id;
    var err = state.draftError;

    var catOpts = catOptions(catTree, 0).map(function (o) {
      return '<option value="' + esc(o.id) + '"' +
             (o.id === d.cat ? ' selected' : '') + '>' + esc(o.label) + '</option>';
    }).join('');

    var stockOpts = STOCK_STATES.map(function (k) {
      return '<option value="' + k[0] + '"' +
             (k[0] === (d.stock || 'in') ? ' selected' : '') + '>' + k[1] + '</option>';
    }).join('');

    /* Shown live rather than after saving, because margin is the number the person
       filling this in is actually deciding. */
    var price = Number(d.price);
    var cost = Number(d.cost);
    var margin = (price > 0 && d.cost !== '' && d.cost != null && !isNaN(cost))
      ? Math.round((price - cost) / price * 1000) / 10 : null;

    return '<div class="modal__head">' +
        '<span class="modal__eyebrow">Company catalog</span>' +
        '<h2 class="modal__title" id="m-title">' +
          esc(isNew ? 'New item' : (d.name || d.sku || 'Item')) + '</h2>' +
        (isNew ? '' : '<button class="modal__remove" data-act="ci-delete">Delete item</button>') +
        modalX() +
      '</div>' +
      '<div class="modal__body">' +
        '<div class="formgrid">' +
          '<label class="field">' +
            '<span class="field__label">Description</span>' +
            '<input class="input" id="ci-name" data-cifield="name" autocomplete="off" ' +
                   'placeholder="Installation technician, per hour" value="' + esc(d.name || '') + '">' +
            (err === 'name' ? '<span class="field__error">An item needs a description.</span>'
                            : '<span class="field__hint">What the item is called everywhere it is listed.</span>') +
          '</label>' +

          '<div class="formgrid formgrid--2">' +
            '<label class="field">' +
              '<span class="field__label">Manufacturer</span>' +
              '<input class="input" data-cifield="mfr" autocomplete="off" ' +
                     'placeholder="Riverside AV" value="' + esc(d.mfr || '') + '">' +
            '</label>' +
            '<label class="field">' +
              '<span class="field__label">SKU</span>' +
              '<input class="input" id="ci-sku" data-cifield="sku" autocomplete="off" ' +
                     'placeholder="LAB-INSTALL" value="' + esc(d.sku || '') + '">' +
              (err === 'sku' ? '<span class="field__error">An item needs a SKU.</span>' : '') +
            '</label>' +
          '</div>' +

          '<label class="field">' +
            '<span class="field__label">Category</span>' +
            '<select class="select" data-cifield="cat">' + catOpts + '</select>' +
            '<span class="field__hint">Decides where it is filed and how it is priced.</span>' +
          '</label>' +

          '<div class="formgrid formgrid--2">' +
            '<label class="field">' +
              '<span class="field__label">MSRP</span>' +
              '<input class="input" id="ci-price" type="number" step="0.01" min="0" ' +
                     'data-cifield="price" placeholder="95.00" value="' +
                     esc(d.price == null ? '' : String(d.price)) + '">' +
              (err === 'price' ? '<span class="field__error">An item needs a price.</span>' : '') +
            '</label>' +
            '<label class="field">' +
              '<span class="field__label">Cost (Optional)</span>' +
              '<input class="input" type="number" step="0.01" min="0" data-cifield="cost" ' +
                     'placeholder="67.93" value="' + esc(d.cost == null ? '' : String(d.cost)) + '">' +
              '<span class="field__hint">' +
                (margin == null ? 'What you pay. Left blank, margin is estimated from MSRP.'
                                : margin + '% profit at this price.') +
              '</span>' +
            '</label>' +
          '</div>' +

          '<div class="formgrid formgrid--2">' +
            '<label class="field">' +
              '<span class="field__label">Availability</span>' +
              '<select class="select" data-cifield="stock">' + stockOpts + '</select>' +
            '</label>' +
            '<label class="field">' +
              '<span class="field__label">Lead time (Optional)</span>' +
              '<input class="input" data-cifield="lead" autocomplete="off" ' +
                     'placeholder="2 weeks" value="' + esc(d.lead || '') + '">' +
            '</label>' +
          '</div>' +

          '<label class="field">' +
            '<span class="field__label">Icon (Optional)</span>' +
            '<input class="input" data-cifield="icon" autocomplete="off" ' +
                   'placeholder="ic-settings" value="' + esc(d.icon || '') + '">' +
          '</label>' +

          '<label class="field">' +
            '<span class="field__label">Notes (Optional)</span>' +
            '<input class="input" data-cifield="blurb" autocomplete="off" ' +
                   'placeholder="Standard rate, business hours" value="' + esc(d.blurb || '') + '">' +
          '</label>' +
        '</div>' +
      '</div>' +
      '<div class="modal__foot">' +
        '<button class="btn btn--ghost" data-close-modal>Cancel</button>' +
        '<button class="btn btn--primary" data-act="ci-save">' +
          (isNew ? 'Add item' : 'Save changes') + '</button>' +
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
      openRecordModal('customitem', d, { cls: 'modal--md', focus: '#ci-name' });
    });
  }

  /* Field edits land on the draft. Price and cost redraw so the live margin keeps
     up with what is being typed. */
  function onItemField(ev, redraw) {
    var t = ev.target;
    if (!t || !t.dataset || t.dataset.cifield === undefined) return;
    if (typeof state === 'undefined' || state.modal !== 'customitem') return;
    state.draft[t.dataset.cifield] = t.value;
    if (redraw && (t.dataset.cifield === 'price' || t.dataset.cifield === 'cost')) {
      /* Focus is put back on the field being typed in, or the caret jumps away
         mid-number every time the margin recalculates. */
      if (typeof refreshModal === 'function') {
        refreshModal('[data-cifield="' + t.dataset.cifield + '"]');
      }
    }
  }
  document.addEventListener('input', function (ev) { onItemField(ev, false); }, true);
  document.addEventListener('change', function (ev) { onItemField(ev, true); }, true);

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
          description: (d.name || d.sku) + ' is no longer in the catalog.' });
      });
    }).catch(function (err) {
      toast('Could not delete that item', { variant: 'error', description: apiMessage(err) });
    });
  }

  document.addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest &&
              ev.target.closest('[data-act="ci-save"], [data-act="ci-delete"]');
    if (!btn) return;
    ev.preventDefault();
    ev.stopPropagation();

    var d = state.draft || {};
    if (btn.dataset.act === 'ci-delete') { deleteCustomItem(d); return; }

    var fail = function (field, msg) {
      state.draftError = field;
      if (typeof refreshModal === 'function') refreshModal('#ci-' + field);
      if (typeof announce === 'function') announce(msg);
    };
    if (!String(d.name || '').trim()) return fail('name', 'An item needs a description.');
    if (!String(d.sku || '').trim()) return fail('sku', 'An item needs a SKU.');
    var price = Number(d.price);
    if (d.price === '' || d.price == null || isNaN(price)) return fail('price', 'An item needs a price.');

    var cost = (d.cost === '' || d.cost == null) ? null : Number(d.cost);
    var isNew = !d.id;
    var body = {
      cat: d.cat,
      name: String(d.name).trim(),
      mfr: String(d.mfr || '').trim(),
      sku: String(d.sku).trim(),
      price: price,
      /* MSRP tracks the price. The catalog quotes one list figure and derives sell
         from it; leaving msrp behind would make the grid and the product page
         disagree about the same item. */
      msrp: price,
      cost: (cost == null || isNaN(cost)) ? null : cost,
      stock: d.stock || 'in',
      icon: String(d.icon || '').trim(),
      lead: String(d.lead || '').trim(),
      blurb: String(d.blurb || '').trim(),
    };

    btn.disabled = true;
    var call = isNew
      ? api('POST', '/catalog/products', body)
      : api('PATCH', '/catalog/products/' + encodeURIComponent(d.id), body);

    call.then(function (saved) {
      closeModal();
      return refreshCompanyCatalog().then(function () {
        toast(isNew ? 'Item added' : 'Item saved', { variant: 'success',
          description: saved.name + (saved.sku ? ' · ' + saved.sku : '') + '.' });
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

  /* Two buttons, injected after render because the page is regenerated by a build
     this file does not own:
       · "Add item" beside Add category, on a company category listing
       · "Edit item" on the product page, for a company product only */
  function injectItemButtons() {
    try {
      if (!online || typeof state === 'undefined') return;

      if (state.route === 'catalog') {
        var head = document.querySelector('.cathead');
        var here = (state.path && state.path[state.path.length - 1]) || null;
        if (head && isCompanyCatId(here) && !head.querySelector('[data-act="ci-add"]')) {
          var add = document.createElement('button');
          add.type = 'button';
          add.className = 'btn btn--sm btn--primary';
          add.dataset.act = 'ci-add';
          add.style.cssText = 'flex:0 0 auto;margin-inline-start:var(--space-2);align-self:center';
          add.textContent = 'Add item';
          add.title = 'Add an item to this category';
          add.addEventListener('click', function () { openCustomItem({ cat: here }); });
          head.appendChild(add);
        }
        return;
      }

      if (state.route === 'product') {
        var actions = document.querySelector('.pagehead__actions');
        if (!actions || actions.querySelector('[data-act="ci-edit"]')) return;
        var row = companyProductById(state.product);
        if (!row) return;                       // AV-iQ item — not ours to edit
        var edit = document.createElement('button');
        edit.type = 'button';
        edit.className = 'btn btn--sm btn--secondary';
        edit.dataset.act = 'ci-edit';
        edit.style.cssText = 'flex:0 0 auto;align-self:center';
        edit.textContent = 'Edit item';
        edit.title = 'Edit this catalog item';
        edit.addEventListener('click', function () {
          /* Read fresh from the API rather than from the in-memory row: the store
             carries the mapped shape, and cost and lead are not on it. Editing from a
             partial copy would blank whatever the form could not see. */
          api('GET', '/catalog/products/' + encodeURIComponent(state.product))
            .then(function (p) { openCustomItem(p); })
            .catch(function (err) {
              toast('Could not open that item', { variant: 'error', description: apiMessage(err) });
            });
        });
        actions.insertBefore(edit, actions.firstChild);
      }
    } catch (e) { /* a missing button must never take the page down */ }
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
    build: 'custom-catalog-2-items',
    openCategory: function (draft) { return openCustomCat(draft || {}); },
    openItem: function (draft) { return openCustomItem(draft || {}); },
    status: function () { return { online: online, booting: booting, restoring: restoring }; }
  };
})();
