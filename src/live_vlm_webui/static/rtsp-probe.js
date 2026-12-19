// SPDX-License-Identifier: Apache-2.0
(() => {
  "use strict";

  window.attachRtspProbe = (input) => {
    const field = input.closest(".rtsp-field");
    const button = document.createElement("button");
    button.type = "button";
    button.id = input.id + "-test";
    button.className = "btn btn-secondary test-rtsp";
    button.style.marginTop = "8px";
    const status = document.createElement("div");
    status.className = "input-hint rtsp-probe-result";
    status.id = input.id + "-status";
    status.setAttribute("role", "status");
    button.setAttribute("aria-describedby", status.id);
    field.append(button, status);

    let active = null;
    function update() {
      const unavailable = input.disabled || field.hidden;
      if (unavailable) clear();
      button.disabled = unavailable || !input.value.trim() || Boolean(active);
      button.textContent = active ? "Testing…" : "Test Connection";
    }

    function clear() {
      active?.abort();
      active = null;
      status.textContent = "";
    }

    function show(message, error) {
      status.textContent = message;
      status.style.color = error ? "var(--error-color)" : "var(--text-secondary)";
    }

    button.addEventListener("click", async () => {
      const url = input.value.trim();
      if (button.disabled || input.disabled || field.hidden) return;
      if (!/^rtsps?:\/\/[^/\s]+/i.test(url)) {
        show("Enter a valid rtsp:// or rtsps:// stream URL.", true);
        return;
      }
      clear();
      const probe = new AbortController();
      active = probe;
      update();
      const timer = setTimeout(() => probe.abort(), 12000);
      try {
        const response = await fetch("/api/multi-camera/rtsp/test", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rtsp_url: url }),
          signal: probe.signal,
          redirect: "error",
        });
        const result = await response.json();
        if (active === probe && input.value.trim() === url) {
          show(result.message, !response.ok || !result.ok);
        }
      } catch {
        if (active === probe) {
          show(probe.signal.aborted ? "Connection test timed out." : "Could not reach the WebUI.", true);
        }
      } finally {
        clearTimeout(timer);
        if (active === probe) {
          active = null;
          update();
        }
      }
    });

    input.addEventListener("input", () => { clear(); update(); });
    // The grid also switches sources programmatically via its global source tabs.
    const observer = new MutationObserver(update);
    observer.observe(field, { attributeFilter: ["hidden"] });
    observer.observe(input, { attributeFilter: ["disabled"] });
    update();
  };
})();
