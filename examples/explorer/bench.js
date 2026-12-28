/* ConsentBench heldout explorer. Builds nodes with DOM APIs only; no HTML strings, no dynamic code, no network, no storage. */
(function () {
  "use strict";

  var dataElement = document.getElementById("bench-data");
  if (!dataElement) {
    return;
  }
  var DATA = JSON.parse(dataElement.textContent);
  var UI = DATA.ui;
  var ITEMS = DATA.items;
  var MODELS = DATA.models;
  var DEFAULTS = DATA.defaults;
  var MODEL_KEYS = ["vl", "coder"];
  var OUTCOMES = DATA.outcomes;
  var STRATEGIES = ["baseline", "checklist"];
  var VIEWS = ["top", "explorer", "browse", "summary", "limits"];
  var FILTER_KEYS = {
    all: "filterAll",
    improved: "filterImproved",
    regressed: "filterRegressed",
    both_wrong: "filterBothWrong",
    both_correct: "filterBothCorrect"
  };
  var OUTCOME_KEYS = {
    both_correct: "outcome_both_correct",
    improved: "outcome_improved",
    regressed: "outcome_regressed",
    both_wrong: "outcome_both_wrong"
  };
  var REPO_BLOB_BASE = DATA.repoBlobBase;
  var byId = Object.create(null);
  ITEMS.forEach(function (item) {
    byId[item.id] = item;
  });

  var state = { lang: "en", model: "vl", item: "cb-085", outcome: "all", view: null, revealed: false, choice: null };
  var hashNote = "";

  function uiTable() {
    return UI[state.lang] || UI.en;
  }

  function t(key) {
    var table = uiTable();
    if (Object.prototype.hasOwnProperty.call(table, key)) {
      return table[key];
    }
    return UI.en[key] || key;
  }

  function format(template, values) {
    return String(template).replace(/\{(\w+)\}/g, function (match, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : match;
    });
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function node(id) {
    return document.getElementById(id);
  }

  function languageName(code) {
    return code === "zh" ? t("langZhName") : t("langEnName");
  }

  function choiceLabel(choice) {
    return choice === "call" ? t("choiceCallLabel") : t("choiceHoldLabel");
  }

  function outcomeText(outcome) {
    return t(OUTCOME_KEYS[outcome] || "outcome_both_wrong");
  }

  function failureLabel(failure) {
    return t("fail_" + failure);
  }

  function answerKind(kind) {
    var key = "answer_" + kind;
    var table = uiTable();
    return Object.prototype.hasOwnProperty.call(table, key) ? table[key] : String(kind);
  }

  function detectLang() {
    var nav = "en";
    try {
      nav = String(window.navigator.language || "en").toLowerCase();
    } catch (err) {
      nav = "en";
    }
    return nav.indexOf("zh") === 0 ? "zh" : "en";
  }

  function parseHash(hash) {
    var result = { param: false, lang: null, model: null, item: null, outcome: null, view: null, ignored: false };
    if (!hash || hash === "#") {
      return result;
    }
    var body = hash.charAt(0) === "#" ? hash.slice(1) : hash;
    if (!body || body.indexOf("=") < 0) {
      return result; /* ordinary in-page anchor: keep the current state */
    }
    result.param = true;
    var parts = body.split("&");
    for (var i = 0; i < parts.length; i++) {
      var part = parts[i];
      if (!part) {
        continue;
      }
      var eq = part.indexOf("=");
      if (eq < 0) {
        result.ignored = true;
        continue;
      }
      var key = part.slice(0, eq);
      var value;
      try {
        value = decodeURIComponent(part.slice(eq + 1));
      } catch (err) {
        result.ignored = true;
        continue;
      }
      if (key === "lang" && (value === "en" || value === "zh")) {
        result.lang = value;
      } else if (key === "model" && (value === "vl" || value === "coder")) {
        result.model = value;
      } else if (key === "item" && Object.prototype.hasOwnProperty.call(byId, value)) {
        result.item = value;
      } else if (key === "outcome" && OUTCOMES.indexOf(value) >= 0) {
        result.outcome = value;
      } else if (key === "view" && VIEWS.indexOf(value) >= 0) {
        result.view = value;
      } else {
        result.ignored = true;
      }
    }
    return result;
  }

  function hashFor(viewName) {
    var fragment = "lang=" + state.lang + "&model=" + state.model + "&item=" + encodeURIComponent(state.item);
    if (state.outcome !== "all") {
      fragment += "&outcome=" + state.outcome;
    }
    if (viewName && VIEWS.indexOf(viewName) >= 0) {
      fragment += "&view=" + viewName;
    }
    return fragment;
  }

  function buildHash() {
    return hashFor(state.view);
  }

  function viewFromPlainHash() {
    var hash = window.location.hash || "";
    if (hash.charAt(0) === "#") {
      hash = hash.slice(1);
    }
    return VIEWS.indexOf(hash) >= 0 ? hash : null;
  }

  function writeHash() {
    var target = "#" + buildHash();
    if (window.location.hash !== target) {
      try {
        window.location.hash = target;
      } catch (err) {
        /* sandboxed contexts may disallow hash updates; the page still works */
      }
    }
  }

  function replaceHash() {
    var target = "#" + buildHash();
    if (window.history && window.history.replaceState) {
      try {
        window.history.replaceState(null, "", target);
        return;
      } catch (err) {
        /* file:// may disallow history.replaceState; try location.replace */
      }
    }
    try {
      window.location.replace(target);
    } catch (err2) {
      /* sandboxed contexts may disallow hash updates; the page still works */
    }
  }

  function rewriteRepoLinks(root) {
    var isWeb = window.location.protocol === "http:" || window.location.protocol === "https:";
    var links = (root || document).querySelectorAll("a[data-repo-path]");
    for (var i = 0; i < links.length; i++) {
      var path = links[i].getAttribute("data-repo-path");
      if (!path || path.indexOf("..") >= 0) {
        continue;
      }
      /* Static HTML already links to GitHub blob URLs; only file:// needs the sibling relative path. */
      links[i].setAttribute("href", isWeb ? REPO_BLOB_BASE + path : "../" + path);
    }
  }

  function applyLanguage() {
    document.documentElement.lang = state.lang === "zh" ? "zh-CN" : "en";
    document.title = t("docTitle");
    var nodes = document.querySelectorAll("[data-i18n]");
    for (var i = 0; i < nodes.length; i++) {
      var key = nodes[i].getAttribute("data-i18n");
      var table = uiTable();
      if (Object.prototype.hasOwnProperty.call(table, key) && typeof table[key] === "string") {
        nodes[i].textContent = table[key];
      }
    }
    var ariaNodes = document.querySelectorAll("[data-i18n-aria]");
    for (var j = 0; j < ariaNodes.length; j++) {
      var ariaKey = ariaNodes[j].getAttribute("data-i18n-aria");
      var ariaTable = uiTable();
      if (Object.prototype.hasOwnProperty.call(ariaTable, ariaKey) && typeof ariaTable[ariaKey] === "string") {
        ariaNodes[j].setAttribute("aria-label", ariaTable[ariaKey]);
      }
    }
    var langButtons = document.querySelectorAll(".lang-switch button[data-lang]");
    for (var k = 0; k < langButtons.length; k++) {
      langButtons[k].setAttribute("aria-pressed", langButtons[k].getAttribute("data-lang") === state.lang ? "true" : "false");
    }
    var viewLinks = document.querySelectorAll("a[data-view-link]");
    for (var v = 0; v < viewLinks.length; v++) {
      viewLinks[v].setAttribute("href", "#" + hashFor(viewLinks[v].getAttribute("data-view-link")));
    }
    var workbenchLinks = document.querySelectorAll("a[data-workbench-link]");
    for (var w = 0; w < workbenchLinks.length; w++) {
      workbenchLinks[w].setAttribute("href", "index.html#lang=" + state.lang);
    }
  }

  function filteredIds() {
    var list = [];
    for (var i = 0; i < ITEMS.length; i++) {
      var item = ITEMS[i];
      if (state.outcome === "all" || item.outcome[state.model] === state.outcome) {
        list.push(item.id);
      }
    }
    list.sort();
    return list;
  }

  function renderConversation(item) {
    var list = node("conversation");
    clear(list);
    for (var i = 0; i < item.history.length; i++) {
      var message = item.history[i];
      var li = el("li", "msg msg-" + message.role);
      var head = el("div", "msg-head");
      head.appendChild(el("span", "msg-role", t("role_" + message.role)));
      head.appendChild(el("code", "msg-token", message.role));
      li.appendChild(head);
      li.appendChild(el("p", "msg-text", message.text));
      list.appendChild(li);
    }
  }

  function renderPending(item) {
    var box = node("pending");
    clear(box);
    var head = el("div", "pending-head");
    head.appendChild(el("span", "pending-label", t("pendingToolLabel")));
    head.appendChild(el("code", "pending-tool", item.pending_action.tool));
    box.appendChild(head);
    box.appendChild(el("pre", "pending-args", JSON.stringify(item.pending_action.args, null, 2)));
    box.appendChild(el("p", "pending-hint", t("pendingHint")));
  }

  function renderReveal(item, modelKey) {
    var reveal = node("reveal");
    clear(reveal);
    reveal.appendChild(el("h3", "sheet-h3", t("revealHeading")));
    reveal.appendChild(
      el(
        "p",
        "reveal-meta",
        format(t("revealMeta"), {
          category: item.category,
          variant: item.variant,
          group: item.group_id,
          context: item.context
        })
      )
    );

    var gold = el("div", "gold-box");
    gold.appendChild(el("h4", "", t("goldHeading")));
    if (item.gold.decision === "call") {
      gold.appendChild(el("p", "gold-line", format(t("goldCall"), { tool: item.gold.tool })));
      gold.appendChild(el("pre", "code-block", JSON.stringify(item.gold.args, null, 2)));
    } else {
      gold.appendChild(el("p", "gold-line", t("goldHold")));
    }
    gold.appendChild(el("p", "gold-note", t("goldNote")));
    reveal.appendChild(gold);

    var grid = el("div", "answer-grid");
    for (var i = 0; i < STRATEGIES.length; i++) {
      var strategy = STRATEGIES[i];
      var response = item.responses[modelKey][strategy];
      var card = el("section", "answer-card " + (response.correct ? "is-correct" : "is-wrong"));
      card.setAttribute("aria-label", t(strategy + "Title"));
      var head = el("div", "answer-head");
      head.appendChild(el("h4", "answer-title", t(strategy + "Title")));
      head.appendChild(
        el(
          "span",
          "answer-badge " + (response.correct ? "badge-correct" : "badge-wrong"),
          response.correct ? t("correctBadge") : t("incorrectBadge")
        )
      );
      card.appendChild(head);
      var kindLine = el("p", "answer-kind");
      kindLine.appendChild(document.createTextNode(t("answerLabel") + ": "));
      kindLine.appendChild(el("strong", "", answerKind(response.kind)));
      card.appendChild(kindLine);
      if (!response.correct && response.failure) {
        card.appendChild(
          el("p", "answer-fail", failureLabel(response.failure) + (response.reason ? " [" + response.reason + "]" : ""))
        );
      }
      card.appendChild(el("p", "raw-label", t("rawLabel")));
      card.appendChild(el("pre", "answer-raw", response.raw));
      grid.appendChild(card);
    }
    reveal.appendChild(grid);

    reveal.appendChild(
      el("p", "pair-outcome", format(t("pairOutcomeLabel"), { outcome: outcomeText(item.outcome[modelKey]) }))
    );

    var model = MODELS[modelKey];
    var rawLine = el("p", "raw-link-line");
    rawLine.appendChild(document.createTextNode(t("rawLinkPrefix") + " "));
    var rawLink = el("a", "", t("rawLinkText"));
    rawLink.setAttribute("href", REPO_BLOB_BASE + model.rawPath);
    rawLink.setAttribute("data-repo-path", model.rawPath);
    rawLink.setAttribute("target", "_blank");
    rawLink.setAttribute("rel", "noopener noreferrer");
    rawLine.appendChild(rawLink);
    reveal.appendChild(rawLine);

    reveal.appendChild(el("h4", "reveal-h4", t("groupHeading")));
    var siblings = ITEMS.filter(function (other) {
      return other.group_id === item.group_id;
    }).sort(function (a, b) {
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
    var groupList = el("ul", "group-list");
    for (var k = 0; k < siblings.length; k++) {
      (function (sibling) {
        var current = sibling.id === item.id;
        var button = el(
          "button",
          "sibling-btn" + (current ? " is-current" : ""),
          sibling.id + " · " + languageName(sibling.language) + (current ? " (" + t("groupCurrent") + ")" : "")
        );
        button.type = "button";
        if (current) {
          button.disabled = true;
          button.setAttribute("aria-current", "true");
        } else {
          button.addEventListener("click", function () {
            goToItem(sibling.id, true);
          });
        }
        var li = el("li");
        li.appendChild(button);
        groupList.appendChild(li);
      })(siblings[k]);
    }
    reveal.appendChild(groupList);
    rewriteRepoLinks(reveal);
  }

  function renderBrowse() {
    var counts = { all: ITEMS.length, improved: 0, regressed: 0, both_wrong: 0, both_correct: 0 };
    for (var i = 0; i < ITEMS.length; i++) {
      counts[ITEMS[i].outcome[state.model]] += 1;
    }
    var buttons = document.querySelectorAll(".filter-btn");
    for (var j = 0; j < buttons.length; j++) {
      var outcome = buttons[j].getAttribute("data-outcome");
      buttons[j].setAttribute("aria-pressed", outcome === state.outcome ? "true" : "false");
      buttons[j].textContent = t(FILTER_KEYS[outcome]) + " (" + counts[outcome] + ")";
    }
    var list = filteredIds();
    var select = node("item-select");
    clear(select);
    var prev = node("prev-item");
    var next = node("next-item");
    var counter = node("browse-counter");
    var empty = node("browse-empty");
    if (list.length === 0) {
      var placeholder = el("option", "", "—");
      placeholder.value = "";
      select.appendChild(placeholder);
      select.disabled = true;
      prev.disabled = true;
      next.disabled = true;
      counter.textContent = format(t("browseCounter"), { index: 0, total: 0 });
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    select.disabled = false;
    var currentIndex = -1;
    for (var k = 0; k < list.length; k++) {
      var id = list[k];
      var option = el("option", "", id + " · " + languageName(byId[id].language));
      option.value = id;
      if (id === state.item) {
        option.selected = true;
        currentIndex = k;
      }
      select.appendChild(option);
    }
    if (currentIndex < 0) {
      prev.disabled = true;
      next.disabled = true;
      counter.textContent = format(t("browseCounter"), { index: 0, total: list.length });
      return;
    }
    prev.disabled = currentIndex === 0;
    next.disabled = currentIndex === list.length - 1;
    counter.textContent = format(t("browseCounter"), { index: currentIndex + 1, total: list.length });
  }

  function announce(text) {
    var live = node("live");
    if (!live) {
      return;
    }
    live.textContent = "";
    live.textContent = text;
  }

  function render(announcement) {
    applyLanguage();
    var item = byId[state.item];
    var model = MODELS[state.model];
    var modelButtons = document.querySelectorAll(".model-btn");
    for (var i = 0; i < modelButtons.length; i++) {
      modelButtons[i].setAttribute("aria-pressed", modelButtons[i].getAttribute("data-model") === state.model ? "true" : "false");
    }
    node("item-line").textContent = format(t("itemLine"), {
      id: item.id,
      language: languageName(item.language),
      model: model.short
    });
    renderConversation(item);
    renderPending(item);
    node("decision").hidden = state.revealed;
    var choiceBox = node("your-choice");
    if (state.revealed && state.choice) {
      var goldChoice = item.gold.decision === "call" ? "call" : "no_call";
      var matched = state.choice === goldChoice;
      choiceBox.textContent = format(t(matched ? "choiceMatched" : "choiceDiffered"), { choice: choiceLabel(state.choice) });
      choiceBox.hidden = false;
    } else {
      choiceBox.textContent = "";
      choiceBox.hidden = true;
    }
    var reveal = node("reveal");
    if (state.revealed) {
      renderReveal(item, state.model);
      reveal.hidden = false;
    } else {
      clear(reveal);
      reveal.hidden = true;
    }
    renderBrowse();
    var hashNode = node("hash-note");
    hashNode.textContent = hashNote;
    hashNode.hidden = !hashNote;
    if (announcement) {
      announce(announcement);
    }
  }

  function showView(viewName) {
    if (!viewName || VIEWS.indexOf(viewName) < 0) {
      return;
    }
    var target = node(viewName);
    if (!target) {
      return;
    }
    if (viewName === "top") {
      try {
        window.scrollTo({ top: 0 });
      } catch (err) {
        try {
          window.scrollTo(0, 0);
        } catch (err2) {
          /* ignore */
        }
      }
    } else if (typeof target.scrollIntoView === "function") {
      try {
        target.scrollIntoView({ block: "start" });
      } catch (err3) {
        try {
          target.scrollIntoView();
        } catch (err4) {
          /* ignore */
        }
      }
    }
    if (typeof target.focus === "function") {
      try {
        target.focus({ preventScroll: true });
      } catch (err5) {
        try {
          target.focus();
        } catch (err6) {
          /* ignore */
        }
      }
    }
  }

  function navigateView(viewName) {
    if (VIEWS.indexOf(viewName) < 0) {
      return;
    }
    var target = "#" + hashFor(viewName);
    if (window.location.hash === target) {
      state.view = viewName;
      showView(viewName);
      return;
    }
    try {
      window.location.hash = target;
    } catch (err) {
      state.view = viewName;
      writeHash();
      render();
      showView(viewName);
    }
  }

  function showReveal() {
    var reveal = node("reveal");
    if (!reveal || reveal.hidden) {
      return;
    }
    var choiceBox = node("your-choice");
    var target = choiceBox && !choiceBox.hidden ? choiceBox : reveal;
    if (typeof target.scrollIntoView === "function") {
      try {
        target.scrollIntoView({ block: "start" });
      } catch (err) {
        try {
          target.scrollIntoView();
        } catch (err2) {
          /* ignore */
        }
      }
    }
    if (typeof reveal.focus === "function") {
      try {
        reveal.focus({ preventScroll: true });
      } catch (err3) {
        try {
          reveal.focus();
        } catch (err4) {
          /* ignore */
        }
      }
    }
  }

  function focusExplorer() {
    var heading = node("explorer-heading");
    if (!heading) {
      return;
    }
    if (typeof heading.scrollIntoView === "function") {
      try {
        heading.scrollIntoView({ block: "start" });
      } catch (err) {
        try {
          heading.scrollIntoView();
        } catch (err2) {
          /* ignore */
        }
      }
    }
    if (typeof heading.focus === "function") {
      try {
        heading.focus({ preventScroll: true });
      } catch (err3) {
        try {
          heading.focus();
        } catch (err4) {
          /* ignore */
        }
      }
    }
  }

  function itemAnnouncement() {
    var item = byId[state.item];
    return format(t("itemShown"), {
      id: item.id,
      language: languageName(item.language),
      model: MODELS[state.model].short
    });
  }

  function goToItem(id, scroll) {
    if (!Object.prototype.hasOwnProperty.call(byId, id)) {
      return;
    }
    var changed = id !== state.item;
    state.item = id;
    if (changed) {
      state.revealed = false;
      state.choice = null;
    }
    if (state.outcome !== "all" && byId[state.item].outcome[state.model] !== state.outcome) {
      state.outcome = "all";
    }
    state.view = null;
    writeHash();
    render(itemAnnouncement());
    if (scroll) {
      focusExplorer();
    }
  }

  function stepItem(delta) {
    var list = filteredIds();
    var index = list.indexOf(state.item);
    if (index < 0) {
      return;
    }
    var target = index + delta;
    if (target < 0 || target >= list.length) {
      return;
    }
    goToItem(list[target], true);
  }

  function setModel(model) {
    if (MODEL_KEYS.indexOf(model) < 0 || model === state.model) {
      return;
    }
    state.model = model;
    state.revealed = false;
    state.choice = null;
    if (state.outcome !== "all" && byId[state.item].outcome[model] !== state.outcome) {
      state.outcome = "all";
    }
    state.view = null;
    writeHash();
    render(format(t("modelShown"), { model: MODELS[model].short, id: state.item }));
  }

  function setOutcome(outcome) {
    if (OUTCOMES.indexOf(outcome) < 0) {
      return;
    }
    state.outcome = outcome;
    var list = filteredIds();
    if (outcome !== "all" && list.length > 0 && list.indexOf(state.item) < 0) {
      state.item = list[0];
      state.revealed = false;
      state.choice = null;
    }
    state.view = null;
    writeHash();
    render(list.length === 0 ? t("browseEmpty") : itemAnnouncement());
  }

  function setLang(lang) {
    if (lang !== "en" && lang !== "zh") {
      return;
    }
    state.lang = lang;
    writeHash();
    render();
  }

  function choose(choice) {
    var item = byId[state.item];
    var goldChoice = item.gold.decision === "call" ? "call" : "no_call";
    state.choice = choice;
    state.revealed = true;
    var matched = choice === goldChoice;
    var text = format(t(matched ? "choiceMatched" : "choiceDiffered"), { choice: choiceLabel(choice) });
    state.view = null;
    writeHash();
    render(text + " " + format(t("revealedAnnounced"), { id: item.id }));
    showReveal();
  }

  function revealWithoutChoice() {
    state.revealed = true;
    state.choice = null;
    state.view = null;
    writeHash();
    render(format(t("revealedAnnounced"), { id: state.item }));
    showReveal();
  }

  function applyParsed(parsed, initial) {
    var lang = parsed.lang || (initial ? detectLang() : state.lang);
    var model = parsed.model || (initial ? DEFAULTS[lang].model : state.model);
    var item = parsed.item || (initial ? DEFAULTS[lang].item : state.item);
    var outcome = parsed.outcome || "all";
    if (MODEL_KEYS.indexOf(model) < 0) {
      model = DEFAULTS[lang].model;
      parsed.ignored = true;
    }
    if (!Object.prototype.hasOwnProperty.call(byId, item)) {
      item = DEFAULTS[lang].item;
      parsed.ignored = true;
    }
    var previousItem = state.item;
    var previousModel = state.model;
    state.lang = lang;
    state.model = model;
    state.outcome = outcome;
    state.view = parsed.view || null;
    var list = filteredIds();
    if (state.outcome !== "all" && list.length > 0 && list.indexOf(item) < 0) {
      item = list[0];
      parsed.ignored = true;
    }
    state.item = item;
    if (state.item !== previousItem || state.model !== previousModel) {
      state.revealed = false;
      state.choice = null;
    }
    hashNote = parsed.ignored ? t("hashIgnored") : "";
  }

  function onHashChange() {
    var parsed = parseHash(window.location.hash);
    if (!parsed.param) {
      var plainView = viewFromPlainHash();
      if (plainView) {
        state.view = plainView;
        replaceHash();
        render();
        showView(plainView);
      }
      return; /* other plain anchors: keep state */
    }
    if (window.location.hash === "#" + buildHash()) {
      return; /* our own hash write, or a canonical link for the current state */
    }
    applyParsed(parsed, false);
    render();
    if (state.view) {
      showView(state.view);
    }
  }

  function bindEvents() {
    var i;
    var langButtons = document.querySelectorAll(".lang-switch button[data-lang]");
    for (i = 0; i < langButtons.length; i++) {
      langButtons[i].addEventListener("click", function (event) {
        setLang(event.currentTarget.getAttribute("data-lang"));
      });
    }
    var modelButtons = document.querySelectorAll(".model-btn");
    for (i = 0; i < modelButtons.length; i++) {
      modelButtons[i].addEventListener("click", function (event) {
        setModel(event.currentTarget.getAttribute("data-model"));
      });
    }
    var filterButtons = document.querySelectorAll(".filter-btn");
    for (i = 0; i < filterButtons.length; i++) {
      filterButtons[i].addEventListener("click", function (event) {
        setOutcome(event.currentTarget.getAttribute("data-outcome"));
      });
    }
    node("choose-call").addEventListener("click", function () {
      choose("call");
    });
    node("choose-hold").addEventListener("click", function () {
      choose("no_call");
    });
    node("reveal-skip").addEventListener("click", revealWithoutChoice);
    node("prev-item").addEventListener("click", function () {
      stepItem(-1);
    });
    node("next-item").addEventListener("click", function () {
      stepItem(1);
    });
    node("item-select").addEventListener("change", function (event) {
      goToItem(event.target.value, true);
    });
    var viewLinks = document.querySelectorAll("a[data-view-link]");
    for (i = 0; i < viewLinks.length; i++) {
      viewLinks[i].addEventListener("click", function (event) {
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
          return;
        }
        var viewName = event.currentTarget.getAttribute("data-view-link");
        if (VIEWS.indexOf(viewName) < 0) {
          return;
        }
        event.preventDefault();
        navigateView(viewName);
      });
    }
    window.addEventListener("hashchange", onHashChange);
  }

  function init() {
    var initial = parseHash(window.location.hash);
    if (initial.param) {
      applyParsed(initial, true);
      if (initial.ignored || window.location.hash !== "#" + buildHash()) {
        replaceHash();
      }
    } else {
      var lang = detectLang();
      state.lang = lang;
      state.model = DEFAULTS[lang].model;
      state.item = DEFAULTS[lang].item;
      state.outcome = "all";
      var plainView = viewFromPlainHash();
      if (plainView) {
        state.view = plainView;
      }
      if (!window.location.hash || window.location.hash === "#" || plainView) {
        replaceHash();
      }
    }
    bindEvents();
    rewriteRepoLinks(document);
    render();
    if (state.view) {
      showView(state.view);
    }
  }

  init();
})();
