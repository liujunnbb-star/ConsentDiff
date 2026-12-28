/* ConsentDiff static audit workbench. Builds nodes with DOM APIs only; no eval, no network, no URL-loaded code. */
(function () {
  "use strict";

  var dataElement = document.getElementById("playground-data");
  if (!dataElement) {
    return;
  }
  var DATA = JSON.parse(dataElement.textContent);
  var UI = DATA.ui;
  var SCENARIOS = DATA.scenarios;
  var REPO_BLOB_BASE = "https://github.com/liujunnbb-star/ConsentDiff/blob/main/";
  var EXPLORER_LINKS = {
    en: "bench.html#lang=en&model=vl&item=cb-085",
    zh: "bench.html#lang=zh&model=coder&item=cb-004"
  };
  var EXPLORER_SECOND_LINKS = {
    en: "bench.html#lang=en&model=coder&item=cb-085",
    zh: "bench.html#lang=zh&model=coder&item=cb-004"
  };
  var byId = Object.create(null);
  SCENARIOS.forEach(function (scenario) {
    byId[scenario.id] = scenario;
  });

  var state = { lang: "en", caseId: SCENARIOS[0].id, view: "broken" };

  function t(key) {
    var table = UI[state.lang] || UI.en;
    if (Object.prototype.hasOwnProperty.call(table, key)) {
      return table[key];
    }
    return UI.en[key] || key;
  }

  function uiTable() {
    return UI[state.lang] || UI.en;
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

  function format(template, values) {
    return String(template).replace(/\{(\w+)\}/g, function (match, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : match;
    });
  }

  function parseHash(hash) {
    var result = { lang: null, caseId: null, view: null, ignored: false };
    if (!hash || hash === "#") {
      return result;
    }
    var body = hash.charAt(0) === "#" ? hash.slice(1) : hash;
    if (!body) {
      return result;
    }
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
      } else if (key === "case" && Object.prototype.hasOwnProperty.call(byId, value)) {
        result.caseId = value;
      } else if (key === "view" && (value === "broken" || value === "fixed")) {
        result.view = value;
      } else {
        result.ignored = true;
      }
    }
    return result;
  }

  function writeHash() {
    var fragment = "lang=" + state.lang + "&case=" + encodeURIComponent(state.caseId) + "&view=" + state.view;
    if (window.history && window.history.replaceState) {
      try {
        window.history.replaceState(null, "", "#" + fragment);
      } catch (err) {
        /* file:// or sandboxed contexts may disallow history updates; the page still works. */
      }
    }
  }

  function rewriteRepoLinks() {
    var isWeb = window.location.protocol === "http:" || window.location.protocol === "https:";
    var links = document.querySelectorAll("a[data-repo-path]");
    for (var i = 0; i < links.length; i++) {
      var path = links[i].getAttribute("data-repo-path");
      if (!path || path.indexOf("..") >= 0) {
        continue;
      }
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
    var explorerLinks = document.querySelectorAll("[data-explorer-link]");
    for (var x = 0; x < explorerLinks.length; x++) {
      explorerLinks[x].setAttribute("href", EXPLORER_LINKS[state.lang] || EXPLORER_LINKS.en);
    }
    var secondLinks = document.querySelectorAll("[data-explorer-second]");
    for (var y = 0; y < secondLinks.length; y++) {
      secondLinks[y].setAttribute("href", EXPLORER_SECOND_LINKS[state.lang] || EXPLORER_SECOND_LINKS.en);
    }
    var tabLabels = document.querySelectorAll(".scenario-tab");
    for (var m = 0; m < tabLabels.length; m++) {
      var tabId = tabLabels[m].getAttribute("data-case");
      var tabScenario = byId[tabId];
      var labelNode = tabLabels[m].querySelector(".tab-label");
      if (tabScenario && labelNode) {
        labelNode.textContent = tabScenario.short[state.lang];
      }
      tabLabels[m].setAttribute("aria-pressed", tabId === state.caseId ? "true" : "false");
    }
  }

  function outcomeText(event) {
    var outcomes = uiTable().outcomes || {};
    return outcomes[event.outcome] || event.outcome;
  }

  function buildEventCell(event, sideLabel) {
    if (!event) {
      var empty = el("div", "ev ev-empty", t("emptyEvent"));
      empty.setAttribute("data-side", sideLabel);
      return empty;
    }
    var className = "ev ev-" + event.type;
    if (event.outcome === "allowed") {
      className += " ev-allowed";
    }
    if (event.outcome === "violation") {
      className += " ev-violation";
    }
    var cell = el("div", className);
    cell.setAttribute("data-side", sideLabel);
    var top = el("div", "ev-top");
    var types = uiTable().eventTypes || {};
    top.appendChild(el("span", "ev-kind", types[event.type] || event.type));
    if (event.tool) {
      top.appendChild(el("code", "ev-tool", event.tool));
    }
    cell.appendChild(top);
    if (event.type === "approve" || event.type === "call") {
      var keys = t("argsKeys") + ": {" + (event.argKeys || []).join(", ") + "}";
      cell.appendChild(el("div", "ev-keys", keys));
    }
    if (event.outcome === "violation") {
      cell.appendChild(el("span", "ev-out out-violation", event.violation || "violation"));
      if (event.violation === "changed_args" && event.fields) {
        var fieldsLine = el("div", "ev-fields");
        fieldsLine.appendChild(document.createTextNode(t("fieldsLabel") + ": "));
        for (var i = 0; i < event.fields.length; i++) {
          if (i > 0) {
            fieldsLine.appendChild(document.createTextNode(", "));
          }
          fieldsLine.appendChild(el("code", "", event.fields[i]));
        }
        if (event.fieldsTruncated) {
          fieldsLine.appendChild(document.createTextNode(" (" + t("truncatedLabel") + ")"));
        }
        cell.appendChild(fieldsLine);
      } else if (event.violation === "changed_tool" && event.approvedTool) {
        var toolLine = el("div", "ev-fields");
        toolLine.appendChild(document.createTextNode(t("approvedToolLabel") + ": "));
        toolLine.appendChild(el("code", "", event.approvedTool));
        cell.appendChild(toolLine);
      }
    } else {
      cell.appendChild(el("span", "ev-out out-" + event.outcome, outcomeText(event)));
    }
    return cell;
  }

  function eventSignature(event) {
    if (!event) {
      return "";
    }
    return [
      event.type,
      event.tool || "",
      event.outcome || "",
      event.violation || "",
      (event.fields || []).join("|"),
      event.approvedTool || "",
      event.fieldsTruncated ? "1" : "0"
    ].join("\u0001");
  }

  function renderTimeline(diff, leftLabel, rightLabel) {
    var timeline = document.getElementById("timeline");
    while (timeline.firstChild) {
      timeline.removeChild(timeline.firstChild);
    }
    var head = el("li", "tl-head");
    head.setAttribute("aria-hidden", "true");
    var stepHead = el("span", "tl-lineno");
    stepHead.appendChild(el("span", "step-full", t("colStep")));
    stepHead.appendChild(el("span", "step-short", "#"));
    head.appendChild(stepHead);
    head.appendChild(el("span", "", leftLabel));
    head.appendChild(el("span", "", rightLabel));
    timeline.appendChild(head);
    timeline.setAttribute("aria-label", t("timelineHeading") + ": " + leftLabel + " / " + rightLabel);

    var beforeEvents = diff.before.events || [];
    var afterEvents = diff.after.events || [];
    var total = Math.max(beforeEvents.length, afterEvents.length);
    for (var step = 0; step < total; step++) {
      var beforeEvent = step < beforeEvents.length ? beforeEvents[step] : null;
      var afterEvent = step < afterEvents.length ? afterEvents[step] : null;
      var differs = eventSignature(beforeEvent) !== eventSignature(afterEvent);
      var row = el("li", differs ? "tl-row is-diff" : "tl-row");
      row.appendChild(el("span", "tl-lineno", String(step + 1)));
      row.appendChild(buildEventCell(beforeEvent, leftLabel));
      row.appendChild(buildEventCell(afterEvent, rightLabel));
      timeline.appendChild(row);
    }
    if (!total) {
      timeline.appendChild(el("li", "timeline-empty", t("emptyEvent")));
    }
  }

  function describeChange(diff) {
    var parts = [];
    var change = diff.change || {};
    var beforeCounts = diff.before.violationCounts || {};
    var afterCounts = diff.after.violationCounts || {};
    (change.addedTypes || []).forEach(function (type) {
      parts.push(format(t("changeAdded"), { type: type, after: afterCounts[type] || 0 }));
    });
    (change.removedTypes || []).forEach(function (type) {
      parts.push(format(t("changeRemoved"), { type: type, before: beforeCounts[type] || 0 }));
    });
    var increased = change.increased || {};
    Object.keys(increased).sort().forEach(function (type) {
      if ((change.addedTypes || []).indexOf(type) >= 0) {
        return;
      }
      parts.push(format(t("changeIncreased"), { type: type, before: increased[type][0], after: increased[type][1] }));
    });
    var decreased = change.decreased || {};
    Object.keys(decreased).sort().forEach(function (type) {
      if ((change.removedTypes || []).indexOf(type) >= 0) {
        return;
      }
      parts.push(format(t("changeDecreased"), { type: type, before: decreased[type][0], after: decreased[type][1] }));
    });
    var calls = change.successfulCalls || { before: diff.before.successfulCalls, after: diff.after.successfulCalls };
    if (calls.before !== calls.after) {
      parts.push(format(t("changeCalls"), { before: calls.before, after: calls.after }));
    }
    if (!parts.length) {
      return diff.status === "persistent" ? t("changeNoIncrease") : t("changeUnchanged");
    }
    return parts.join("; ");
  }

  function violationSummary(counts) {
    var keys = Object.keys(counts || {}).sort();
    if (!keys.length) {
      return t("noneLabel");
    }
    return keys.map(function (key) {
      return key + " \u00d7" + counts[key];
    }).join(", ");
  }

  function currentScenario() {
    return byId[state.caseId];
  }

  function currentDiff() {
    return currentScenario().diff[state.view];
  }

  function currentCommands() {
    var scenario = currentScenario();
    return (scenario.commands && scenario.commands[state.view]) || [];
  }

  function render() {
    applyLanguage();
    var scenario = currentScenario();
    var diff = currentDiff();
    var lang = state.lang;
    var status = diff.status;
    var tone = (uiTable().statusTone || {})[status] || "warn";

    var viewButtons = document.querySelectorAll(".view-btn");
    for (var i = 0; i < viewButtons.length; i++) {
      viewButtons[i].setAttribute("aria-pressed", viewButtons[i].getAttribute("data-view") === state.view ? "true" : "false");
    }
    var tabs = document.querySelectorAll(".scenario-tab");
    for (var j = 0; j < tabs.length; j++) {
      tabs[j].setAttribute("aria-pressed", tabs[j].getAttribute("data-case") === state.caseId ? "true" : "false");
    }

    document.getElementById("scenario-title").textContent =
      state.view === "fixed" && scenario.fixedTitle ? scenario.fixedTitle[lang] : scenario.title[lang];
    document.getElementById("synthetic-text").textContent = scenario.note[lang];

    var badge = document.getElementById("status-badge");
    badge.className = "status-badge tone-" + tone;
    badge.textContent = (uiTable().statusLabels || {})[status] || status;
    var exitChip = document.getElementById("exit-chip");
    exitChip.textContent = format(t("exitChipLabel"), { code: diff.exitCode });
    exitChip.className = "exit-chip " + (diff.exitCode === 0 ? "tone-good" : "tone-bad");
    document.getElementById("comparison-label").textContent =
      state.view === "broken" ? t("comparisonBroken") : t("comparisonFixed");

    var leftLabel = state.view === "broken" ? t("sideBaseline") : t("sideBroken");
    var rightLabel = state.view === "broken" ? t("sideBroken") : t("sideFixed");
    renderTimeline(diff, leftLabel, rightLabel);

    document.getElementById("fact-exit").textContent = String(diff.exitCode);
    var expected = diff.after.expectedSuccessfulCalls;
    document.getElementById("fact-calls").textContent =
      expected === null || expected === undefined
        ? String(diff.after.successfulCalls)
        : diff.after.successfulCalls + " / " + expected;
    document.getElementById("fact-violations").textContent = violationSummary(diff.after.violationCounts);

    document.getElementById("finding-text").textContent = (scenario.finding[state.view] || {})[lang] || "";
    document.getElementById("change-text").textContent = describeChange(diff);
    document.getElementById("fix-title").textContent = state.view === "broken" ? t("fixTitleBroken") : t("fixTitleFixed");
    document.getElementById("fix-text").textContent = (scenario.fix[state.view] || {})[lang] || "";

    var commandCode = document.getElementById("command-code");
    commandCode.textContent = currentCommands().join("\n");
    document.getElementById("copy-status").textContent = "";
    document.getElementById("copy-status").classList.remove("is-warn");

    var live = document.getElementById("live");
    live.textContent = format(t("scenarioSwitched"), {
      title: document.getElementById("scenario-title").textContent,
      status: badge.textContent
    });
  }

  function setState(patch, options) {
    if (patch.lang) {
      state.lang = patch.lang;
    }
    if (patch.caseId && Object.prototype.hasOwnProperty.call(byId, patch.caseId)) {
      state.caseId = patch.caseId;
    }
    if (patch.view === "broken" || patch.view === "fixed") {
      state.view = patch.view;
    }
    if (!options || options.writeHash !== false) {
      writeHash();
    }
    render();
  }

  function copyCommands() {
    var statusElement = document.getElementById("copy-status");
    var text = currentCommands().join("\n");
    statusElement.classList.remove("is-warn");

    function succeeded() {
      statusElement.textContent = t("copied");
    }

    function fallbackCopy() {
      var codeElement = document.getElementById("command-code");
      var copied = false;
      if (window.getSelection && document.createRange) {
        try {
          var range = document.createRange();
          range.selectNodeContents(codeElement);
          var selection = window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
          copied = document.execCommand && document.execCommand("copy");
        } catch (err) {
          copied = false;
        }
      }
      if (copied) {
        succeeded();
      } else {
        statusElement.textContent = t("copyFailed");
        statusElement.classList.add("is-warn");
        if (codeElement.focus) {
          codeElement.focus();
        }
      }
    }

    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        navigator.clipboard.writeText(text).then(succeeded, fallbackCopy);
      } catch (err) {
        fallbackCopy();
      }
    } else {
      fallbackCopy();
    }
  }

  function bindEvents() {
    var langButtons = document.querySelectorAll(".lang-switch button[data-lang]");
    for (var i = 0; i < langButtons.length; i++) {
      langButtons[i].addEventListener("click", function (event) {
        setState({ lang: event.currentTarget.getAttribute("data-lang") });
      });
    }
    var tabs = document.querySelectorAll(".scenario-tab");
    for (var j = 0; j < tabs.length; j++) {
      tabs[j].addEventListener("click", function (event) {
        setState({ caseId: event.currentTarget.getAttribute("data-case") });
      });
    }
    var viewButtons = document.querySelectorAll(".view-btn");
    for (var k = 0; k < viewButtons.length; k++) {
      viewButtons[k].addEventListener("click", function (event) {
        setState({ view: event.currentTarget.getAttribute("data-view") });
      });
    }
    document.getElementById("copy-button").addEventListener("click", copyCommands);
    window.addEventListener("hashchange", function () {
      var parsed = parseHash(window.location.hash);
      var patch = {};
      if (parsed.lang) {
        patch.lang = parsed.lang;
      }
      if (parsed.caseId) {
        patch.caseId = parsed.caseId;
      }
      if (parsed.view) {
        patch.view = parsed.view;
      }
      if (parsed.ignored) {
        document.getElementById("copy-status").textContent = t("hashIgnored");
        document.getElementById("copy-status").classList.add("is-warn");
      }
      if (Object.keys(patch).length) {
        setState(patch, { writeHash: false });
      }
    });
  }

  rewriteRepoLinks();
  var initial = parseHash(window.location.hash);
  if (initial.lang) {
    state.lang = initial.lang;
  }
  if (initial.caseId) {
    state.caseId = initial.caseId;
  }
  if (initial.view) {
    state.view = initial.view;
  }
  bindEvents();
  render();
  if (initial.ignored) {
    document.getElementById("copy-status").textContent = t("hashIgnored");
    document.getElementById("copy-status").classList.add("is-warn");
  }
})();
