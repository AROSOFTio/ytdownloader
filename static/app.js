(function () {
  "use strict";

  var activeStreams = new Map();

  function toPercent(value) {
    var num = Number(value);
    if (!Number.isFinite(num)) {
      return null;
    }
    if (num < 0) {
      return 0;
    }
    if (num > 100) {
      return 100;
    }
    return Math.round(num * 100) / 100;
  }

  function formatPercent(value) {
    if (value === null) {
      return "-";
    }
    if (Math.floor(value) === value) {
      return value.toString() + "%";
    }
    return value.toFixed(2).replace(/\.00$/, "") + "%";
  }

  function setStatusBadge(el, status) {
    if (!el) {
      return;
    }

    var base = "rounded-full px-3 py-1 text-xs font-medium uppercase tracking-wide";
    var colorMap = {
      queued: "bg-amber-100 text-amber-800",
      starting: "bg-indigo-100 text-indigo-800",
      downloading: "bg-sky-100 text-sky-800",
      processing: "bg-violet-100 text-violet-800",
      finished: "bg-emerald-100 text-emerald-800",
      error: "bg-rose-100 text-rose-800"
    };

    el.className = base + " " + (colorMap[status] || "bg-slate-100 text-slate-700");
    el.textContent = status;
  }

  function updateCard(card, payload) {
    var status = payload.status || "unknown";
    var jobId = card.getAttribute("data-job-id");

    var statusEl = card.querySelector('[data-field="status"]');
    var msgEl = card.querySelector('[data-field="msg"]');
    var percentEl = card.querySelector('[data-field="percent"]');
    var speedEl = card.querySelector('[data-field="speed"]');
    var etaEl = card.querySelector('[data-field="eta"]');
    var filenameEl = card.querySelector('[data-field="filename"]');
    var barEl = card.querySelector('[data-field="bar"]');
    var linkEl = card.querySelector('[data-field="download-link"]');

    setStatusBadge(statusEl, status);

    if (msgEl) {
      msgEl.textContent = payload.msg || "-";
    }
    if (speedEl) {
      speedEl.textContent = payload.speed || "-";
    }
    if (etaEl) {
      etaEl.textContent = payload.eta || "-";
    }
    if (filenameEl) {
      filenameEl.textContent = payload.filename || "-";
    }

    var percent = toPercent(payload.percent);
    if (percentEl) {
      percentEl.textContent = formatPercent(percent);
    }
    if (barEl && percent !== null) {
      barEl.style.width = percent + "%";
    }

    if (barEl && status === "error") {
      barEl.classList.remove("bg-sky-600");
      barEl.classList.add("bg-rose-600");
    }

    if (barEl && status === "finished") {
      barEl.style.width = "100%";
      barEl.classList.remove("bg-sky-600");
      barEl.classList.add("bg-emerald-600");
    }

    if (linkEl && status === "finished" && payload.filename) {
      linkEl.href = "/downloads/" + encodeURIComponent(jobId) + "/" + encodeURIComponent(payload.filename);
      linkEl.classList.remove("hidden");
    }
  }

  function connectCard(card) {
    if (!card) {
      return;
    }

    var jobId = card.getAttribute("data-job-id");
    if (!jobId || activeStreams.has(jobId)) {
      return;
    }

    var source = new EventSource("/api/events/" + encodeURIComponent(jobId));
    activeStreams.set(jobId, source);

    source.onmessage = function (event) {
      var payload;
      try {
        payload = JSON.parse(event.data);
      } catch (error) {
        return;
      }

      updateCard(card, payload);

      if (payload.status === "finished" || payload.status === "error") {
        source.close();
        activeStreams.delete(jobId);
      }
    };

    source.onerror = function () {
      var statusEl = card.querySelector('[data-field="status"]');
      if (statusEl && statusEl.textContent !== "finished" && statusEl.textContent !== "error") {
        setStatusBadge(statusEl, "starting");
        statusEl.textContent = "connecting";
      }
    };
  }

  function cleanupOrphanStreams() {
    activeStreams.forEach(function (source, jobId) {
      var node = document.querySelector('[data-job-id="' + jobId + '"]');
      if (!node) {
        source.close();
        activeStreams.delete(jobId);
      }
    });
  }

  function connectFromRoot(root) {
    if (!root) {
      return;
    }

    if (root.matches && root.matches("[data-job-id]")) {
      connectCard(root);
    }

    var cards = root.querySelectorAll ? root.querySelectorAll("[data-job-id]") : [];
    cards.forEach(function (card) {
      connectCard(card);
    });

    cleanupOrphanStreams();
  }

  document.addEventListener("DOMContentLoaded", function () {
    connectFromRoot(document);
  });

  document.body.addEventListener("htmx:afterSwap", function (event) {
    connectFromRoot(event.target);
  });
})();
