document.addEventListener("DOMContentLoaded", () => {
  // Confirmation dialogs for destructive actions
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const msg = form.getAttribute("data-confirm") || "Are you sure?";
      if (!window.confirm(msg)) {
        event.preventDefault();
      }
    });
  });

  // URL line counter on Collection page
  const urlTextarea = document.getElementById("urls-input");
  const urlCountBadge = document.getElementById("url-line-count");
  if (urlTextarea && urlCountBadge) {
    const updateLineCount = () => {
      const lines = urlTextarea.value
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean);
      urlCountBadge.textContent = `${lines.length} URL${lines.length === 1 ? "" : "s"}`;
    };
    urlTextarea.addEventListener("input", updateLineCount);
    updateLineCount();
  }

  // Insert sample URLs helper
  const sampleBtn = document.getElementById("fill-sample-urls");
  if (sampleBtn && urlTextarea) {
    sampleBtn.addEventListener("click", () => {
      urlTextarea.value = [
        "https://sample.gigscope.local/gigs/flask-web-app-development",
        "https://sample.gigscope.local/gigs/technical-seo-audit-report",
        "https://sample.gigscope.local/gigs/minimal-brand-identity-kit"
      ].join("\n");
      urlTextarea.dispatchEvent(new Event("input"));
    });
  }

  // Poll collection job progress while active
  const progressRoot = document.getElementById("collection-progress-root");
  if (progressRoot && progressRoot.dataset.active === "true") {
    const poll = async () => {
      try {
        const resp = await fetch("/collection/status");
        if (!resp.ok) return;
        const data = await resp.json();
        updateCollectionUI(data);
        if (data.active) {
          window.setTimeout(poll, 700);
        } else {
          window.location.reload();
        }
      } catch (_err) {
        window.setTimeout(poll, 1500);
      }
    };
    window.setTimeout(poll, 600);
  }

  // Bulk selection on Gig Database table
  const selectAll = document.getElementById("select-all-gigs");
  const rowChecks = Array.from(document.querySelectorAll(".gig-row-check"));
  const bulkDeleteBtn = document.getElementById("bulk-delete-btn");
  const bulkExportBtn = document.getElementById("bulk-export-btn");
  const selectedCountEl = document.getElementById("selected-count");

  function syncBulkControls() {
    const checked = rowChecks.filter((cb) => cb.checked);
    const count = checked.length;
    if (selectedCountEl) selectedCountEl.textContent = String(count);
    if (bulkDeleteBtn) bulkDeleteBtn.disabled = count === 0;
    if (bulkExportBtn) bulkExportBtn.disabled = count === 0;
    if (selectAll && rowChecks.length > 0) {
      selectAll.checked = count === rowChecks.length;
    }
  }

  if (selectAll) {
    selectAll.addEventListener("change", () => {
      rowChecks.forEach((cb) => {
        cb.checked = selectAll.checked;
      });
      syncBulkControls();
    });
  }
  rowChecks.forEach((cb) => cb.addEventListener("change", syncBulkControls));
  syncBulkControls();

  if (bulkExportBtn) {
    bulkExportBtn.addEventListener("click", () => {
      const ids = rowChecks.filter((cb) => cb.checked).map((cb) => cb.value);
      if (ids.length === 0) return;
      const form = document.getElementById("bulk-export-form");
      const input = document.getElementById("bulk-export-ids-csv");
      if (form && input) {
        input.value = ids.join(",");
        form.submit();
      }
    });
  }
});

function updateCollectionUI(data) {
  const fields = ["total", "processed", "successful", "duplicates", "failed", "remaining"];
  fields.forEach((key) => {
    const el = document.getElementById(`stat-${key}`);
    if (el && data[key] !== undefined) el.textContent = String(data[key]);
  });

  const bar = document.getElementById("collection-progress-bar");
  if (bar && data.total > 0) {
    const pct = Math.round((data.processed / data.total) * 100);
    bar.style.width = `${pct}%`;
    bar.textContent = `${pct}%`;
  }
}
