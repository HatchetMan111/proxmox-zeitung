(function () {
  var THRESHOLD = 60;
  var startX = 0;
  var startY = 0;

  document.addEventListener(
    "touchstart",
    function (e) {
      startX = e.touches[0].clientX;
      startY = e.touches[0].clientY;
    },
    { passive: true }
  );

  document.addEventListener(
    "touchend",
    function (e) {
      var dx = e.changedTouches[0].clientX - startX;
      var dy = e.changedTouches[0].clientY - startY;
      if (Math.abs(dx) < THRESHOLD || Math.abs(dx) < Math.abs(dy) * 1.5) return;

      var body = document.body;
      var target = dx < 0 ? body.getAttribute("data-next") : body.getAttribute("data-prev");
      if (target) window.location.href = target;
    },
    { passive: true }
  );

  // Pfeiltasten fuers Testen am Desktop
  document.addEventListener("keydown", function (e) {
    var body = document.body;
    if (e.key === "ArrowLeft") {
      var prev = body.getAttribute("data-prev");
      if (prev) window.location.href = prev;
    } else if (e.key === "ArrowRight") {
      var next = body.getAttribute("data-next");
      if (next) window.location.href = next;
    }
  });
})();
