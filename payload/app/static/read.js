(function () {
  document.addEventListener("DOMContentLoaded", function () {
    var edition = document.body.getAttribute("data-edition");
    if (!edition) return;

    var slug = document.body.getAttribute("data-slug");
    if (slug) {
      // Artikelseite: als gelesen markieren (fire-and-forget, kein Fehler stoert das Lesen)
      fetch("/read/" + encodeURIComponent(edition) + "/" + encodeURIComponent(slug), {
        method: "POST",
      }).catch(function () {});
      return;
    }

    // Titelseite: bereits gelesene Artikel dezent markieren
    fetch("/read/" + encodeURIComponent(edition))
      .then(function (r) {
        return r.ok ? r.json() : [];
      })
      .then(function (readSlugs) {
        var set = {};
        readSlugs.forEach(function (s) {
          set[s] = true;
        });
        document.querySelectorAll("[data-slug]").forEach(function (el) {
          if (set[el.getAttribute("data-slug")]) {
            el.classList.add("read");
          }
        });
      })
      .catch(function () {});
  });
})();
