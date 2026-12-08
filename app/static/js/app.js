(function () {
  const savedTheme = localStorage.getItem("applify-theme") || "light";
  document.documentElement.setAttribute("data-theme", savedTheme);

  window.toggleTheme = function () {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("applify-theme", next);
  };

  window.closeOverlays = function () {
    const drawer = document.getElementById("drawer-root");
    if (drawer) drawer.innerHTML = "";
    const modal = document.getElementById("modal-root");
    if (modal) modal.innerHTML = "";
  };

  window.copyText = async function (text, btn) {
    try {
      await navigator.clipboard.writeText(text);
      if (btn) {
        const orig = btn.textContent;
        btn.textContent = "Copied!";
        setTimeout(() => { btn.textContent = orig; }, 1400);
      }
      window.showToast("Copied to clipboard", "success");
    } catch (err) {
      window.showToast("Could not copy text", "error");
    }
  };

  window.showToast = function (message, kind) {
    const container = document.getElementById("toast-container");
    if (!container) return;
    const el = document.createElement("div");
    el.className = "toast" + (kind ? " toast-" + kind : "");
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3500);
  };

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") window.closeOverlays();
  });

  document.body.addEventListener("htmx:beforeSwap", function (evt) {
    const status = evt.detail.xhr.status;
    if (status === 400 || status === 422 || status === 502) {
      evt.detail.shouldSwap = true;
      evt.detail.isError = false;
    }
  });

  document.body.addEventListener("htmx:afterSwap", function () {
    document.querySelectorAll("#toast-container .toast").forEach(function (el) {
      if (!el.dataset.bound) {
        el.dataset.bound = "1";
        setTimeout(() => el.remove(), 3800);
      }
    });
  });
})();
