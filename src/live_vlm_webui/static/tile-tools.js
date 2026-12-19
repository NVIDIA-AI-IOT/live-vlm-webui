// SPDX-License-Identifier: Apache-2.0
// Presentation only. The original stream and unformatted result stay intact.
(() => {
  "use strict";

  // Consume Marked tokens instead of parsing generated HTML. Model output never
  // supplies element names, URLs or attributes. Links and images show labels.
  function appendMarkdown(parent, tokens) {
    for (const token of tokens) {
      const add = (name, target = parent) => {
        const element = document.createElement(name);
        target.append(element);
        return element;
      };
      switch (token.type) {
        case "space": break;
        case "br": add("br"); break;
        case "hr": add("hr"); break;
        case "heading": appendMarkdown(add("h4"), token.tokens); break;
        case "paragraph": appendMarkdown(add("p"), token.tokens); break;
        case "blockquote": case "strong": case "em": case "del":
          appendMarkdown(add(token.type), token.tokens);
          break;
        case "code": add("code", add("pre")).textContent = token.text; break;
        case "codespan": add("code").textContent = token.text; break;
        case "list": {
          const list = add(token.ordered ? "ol" : "ul");
          if (token.ordered) list.start = token.start;
          for (const item of token.items) appendMarkdown(add("li", list), item.tokens);
          break;
        }
        case "table": {
          const table = add("table");
          const row = (cells, tag) => {
            const tr = add("tr", table);
            for (const cell of cells) appendMarkdown(add(tag, tr), cell.tokens);
          };
          row(token.header, "th");
          for (const cells of token.rows) row(cells, "td");
          break;
        }
        case "checkbox": parent.append(token.checked ? "☑ " : "☐ "); break;
        default:
          if (token.tokens) appendMarkdown(parent, token.tokens);
          else parent.append(token.text ?? token.raw ?? "");
      }
    }
  }

  const paths = {
    mirror: "M12 2v20M8 5v14H2zM16 5v14h6z",
    fullscreen: "M8 3H3v5M16 3h5v5M8 21H3v-5M16 21h5v-5",
    exit: "M3 8h5V3M21 8h-5V3M3 16h5v5M21 16h-5v5",
    markdown: "m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
    copy: "M8 8h13v13H8zM4 16H3V3h13v1",
    copied: "m4 12 5 5L20 6",
    error: "M12 5v9m0 4v1",
  };

  function group(parent, label) {
    const container = document.createElement("div");
    container.className = "tile-tools";
    container.setAttribute("role", "group");
    container.setAttribute("aria-label", label);
    parent.append(container);
    return container;
  }

  function button(parent, name, label, title) {
    const control = document.createElement("button");
    control.type = "button";
    control.className = "tile-tool tile-" + name;
    const ns = "http://www.w3.org/2000/svg";
    const icon = document.createElementNS(ns, "svg");
    icon.setAttribute("viewBox", "0 0 24 24");
    icon.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(ns, "path");
    icon.append(path);
    const text = document.createElement("span");
    control.append(icon, text);
    parent.append(control);
    function update(image, caption, hint) {
      path.setAttribute("d", paths[image]);
      text.textContent = caption;
      control.title = hint;
      control.setAttribute("aria-label", hint);
    }
    update(name, label, title);
    return { control, update };
  }

  function attach({ card, video, number, response }) {
    const stage = card.querySelector(".video-stage");
    const heading = card.querySelector(".description-heading");
    const preview = group(stage, `Camera ${number} preview`);
    const output = group(heading, `Camera ${number} response`);
    const mirror = button(preview, "mirror", "Mirror", "Mirror video");
    const fullscreen = button(preview, "fullscreen", "Fullscreen", "Fullscreen video");
    const markdown = button(output, "markdown", "Markdown", "Render Markdown");
    const copy = button(output, "copy", "Copy", "Copy VLM response");
    const feedback = document.createElement("span");
    feedback.className = "visually-hidden";
    feedback.setAttribute("role", "status");
    output.append(feedback);
    const overlay = document.createElement("div");
    overlay.className = "tile-overlay";
    const caption = document.createElement("div");
    caption.className = "tile-overlay-heading";
    caption.textContent = `Camera ${number} · VLM Output`;
    const live = document.createElement("div");
    live.className = "tile-overlay-response";
    live.tabIndex = 0;
    overlay.append(caption, live);
    stage.append(overlay);

    let raw = "";
    let hasResponse = false;
    let formatted = Boolean(window.marked?.lexer);
    markdown.control.disabled = !formatted;

    function render() {
      markdown.control.setAttribute("aria-pressed", String(formatted));
      copy.control.disabled = !hasResponse;
      const content = document.createDocumentFragment();
      if (formatted && hasResponse) {
        try {
          appendMarkdown(content, window.marked.lexer(raw, { gfm: true, breaks: true }));
        } catch {
          content.replaceChildren(raw);
        }
      } else content.append(raw);
      for (const target of [live, response]) {
        target.classList.toggle("tile-formatted", formatted && hasResponse);
        target.replaceChildren(target === live ? content.cloneNode(true) : content);
      }
    }

    function setResponse(value, ready = true) {
      const next = String(value ?? "");
      const valid = ready && Boolean(next.trim());
      if (next === raw && valid === hasResponse) return;
      raw = next;
      hasResponse = valid;
      response.title = hasResponse ? raw : "";
      render();
    }

    markdown.control.addEventListener("click", () => {
      formatted = !formatted;
      render();
    });

    let copyTimer;
    copy.control.addEventListener("click", async () => {
      const original = raw;
      try {
        await navigator.clipboard.writeText(original);
        copy.update("copied", "Copied", "Copied to clipboard");
        feedback.textContent = "Response copied";
      } catch {
        // Keep the exact source selectable if clipboard permission was denied.
        const manual = document.createElement("textarea");
        manual.className = "tile-manual-copy";
        manual.readOnly = true;
        manual.value = original;
        manual.setAttribute("aria-label", "Copy selected response, then press Escape");
        manual.addEventListener("blur", () => manual.remove(), { once: true });
        manual.addEventListener("keydown", (event) => {
          if (event.key === "Escape") copy.control.focus();
        });
        output.parentElement.after(manual);
        manual.focus();
        manual.select();
        copy.update("error", "Ctrl+C", "Copy the selected text manually");
        feedback.textContent = "Clipboard unavailable. Copy the selected text manually.";
      }
      clearTimeout(copyTimer);
      copyTimer = setTimeout(() => {
        copy.update("copy", "Copy", "Copy VLM response");
        feedback.textContent = "";
      }, 1800);
    });

    mirror.control.setAttribute("aria-pressed", "false");
    mirror.control.addEventListener("click", () => {
      const mirrored = video.classList.toggle("mirrored");
      mirror.control.setAttribute("aria-pressed", String(mirrored));
    });

    function updateFullscreen() {
      const active = document.fullscreenElement === stage || stage.classList.contains("tile-expanded");
      if (active) fullscreen.update("exit", "Exit", "Exit fullscreen");
      else fullscreen.update("fullscreen", "Fullscreen", "Fullscreen video");
      (active ? caption : heading).append(output);
      fullscreen.control.focus({ preventScroll: true });
    }
    stage.addEventListener("fullscreenchange", updateFullscreen);
    function expandInWindow(enabled) {
      stage.classList.toggle("tile-expanded", enabled);
      updateFullscreen();
    }
    stage.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && stage.classList.contains("tile-expanded")) expandInWindow(false);
    });
    fullscreen.control.addEventListener("click", async () => {
      if (stage.classList.contains("tile-expanded")) return expandInWindow(false);
      if (document.fullscreenElement === stage) return document.exitFullscreen();
      try {
        await stage.requestFullscreen();
      } catch {
        // Keep the overlay available in browsers without element fullscreen.
        expandInWindow(true);
      }
    });
    setResponse(response.textContent, false);
    return { setResponse };
  }

  window.LiveVlmTileTools = { attach };
})();
