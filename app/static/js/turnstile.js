// Renders Turnstile widgets, including the ones HTMX swaps in later.
function renderTurnstileWidgets() {
  if (!window.turnstile) return;
  document.querySelectorAll(".ts-widget:not([data-rendered])").forEach(function (el) {
    el.dataset.rendered = "1";
    window.turnstile.render(el, { sitekey: el.dataset.sitekey, appearance: "interaction-only" });
  });
}

document.addEventListener("htmx:load", renderTurnstileWidgets);

// A token is valid only once, so a form that stays on screen needs a new one.
document.addEventListener("htmx:afterRequest", function (event) {
  const widget = event.detail.elt.querySelector && event.detail.elt.querySelector(".ts-widget[data-rendered]");
  if (widget && window.turnstile) window.turnstile.reset(widget);
});
