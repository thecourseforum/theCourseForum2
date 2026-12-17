(function (global) {
  function init() {
    document.querySelectorAll("time[data-local-time]").forEach(function (el) {
      const date = new Date(el.dateTime);
      if (Number.isNaN(date.getTime())) return;
      const options = { dateStyle: "medium" };
      if (el.dataset.localTime === "datetime") {
        options.timeStyle = "short";
      }
      el.textContent = new Intl.DateTimeFormat("en-US", options).format(date);
    });
  }

  global.TcfReviewDates = { init };
  init();
})(window);
