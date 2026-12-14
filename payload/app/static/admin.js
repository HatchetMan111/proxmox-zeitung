(function () {
  function getDragAfterElement(container, y) {
    var els = [].slice.call(container.querySelectorAll("li:not(.dragging)"));
    return els.reduce(
      function (closest, child) {
        var box = child.getBoundingClientRect();
        var offset = y - box.top - box.height / 2;
        if (offset < 0 && offset > closest.offset) {
          return { offset: offset, element: child };
        }
        return closest;
      },
      { offset: -Infinity, element: null }
    ).element;
  }

  document.addEventListener("DOMContentLoaded", function () {
    var list = document.getElementById("category-order-list");
    if (list) {
      var dragEl = null;
      [].slice.call(list.querySelectorAll("li")).forEach(function (li) {
        li.addEventListener("dragstart", function () {
          dragEl = li;
          li.classList.add("dragging");
        });
        li.addEventListener("dragend", function () {
          li.classList.remove("dragging");
        });
      });
      list.addEventListener("dragover", function (e) {
        e.preventDefault();
        if (!dragEl) return;
        var after = getDragAfterElement(list, e.clientY);
        if (after == null) {
          list.appendChild(dragEl);
        } else {
          list.insertBefore(dragEl, after);
        }
      });
    }

    var orderForm = document.getElementById("order-form");
    if (orderForm) {
      orderForm.addEventListener("submit", function () {
        var cats = [].slice.call(list.querySelectorAll("li")).map(function (li) {
          return li.getAttribute("data-cat");
        });
        document.getElementById("order-input").value = cats.join(",");
      });
    }

    [].slice.call(document.querySelectorAll(".priority-select")).forEach(function (sel) {
      sel.addEventListener("change", function () {
        sel.closest("form").submit();
      });
    });
  });
})();
