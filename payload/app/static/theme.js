(function () {
  var root = document.documentElement;
  var THEME_KEY = "zeitung-theme";
  var FONT_KEY = "zeitung-font-scale";

  function systemPrefersDark() {
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  }

  function currentIsDark() {
    var attr = root.getAttribute("data-theme");
    if (attr === "dark") return true;
    if (attr === "light") return false;
    return systemPrefersDark();
  }

  function scale() {
    var v = parseFloat(root.style.getPropertyValue("--font-scale"));
    return isNaN(v) ? 1 : v;
  }

  function setScale(v) {
    v = Math.max(0.8, Math.min(1.6, Math.round(v * 10) / 10));
    root.style.setProperty("--font-scale", v);
    try {
      localStorage.setItem(FONT_KEY, v);
    } catch (e) {}
  }

  document.addEventListener("DOMContentLoaded", function () {
    var themeBtn = document.getElementById("theme-toggle");
    if (themeBtn) {
      themeBtn.addEventListener("click", function () {
        var next = currentIsDark() ? "light" : "dark";
        root.setAttribute("data-theme", next);
        try {
          localStorage.setItem(THEME_KEY, next);
        } catch (e) {}
      });
    }

    var dec = document.getElementById("font-dec");
    var inc = document.getElementById("font-inc");
    if (dec) dec.addEventListener("click", function () { setScale(scale() - 0.1); });
    if (inc) inc.addEventListener("click", function () { setScale(scale() + 0.1); });
  });
})();
