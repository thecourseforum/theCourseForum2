(function (global) {
  const dateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" });
  const dateTimeFormat = new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
  const labelDateFormat = new Intl.DateTimeFormat("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
  const labelTimeFormat = new Intl.DateTimeFormat("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });

  let tooltip = null;

  function ensureTooltip() {
    if (!tooltip) {
      tooltip = document.createElement("div");
      tooltip.className = "review-date-tooltip";
      tooltip.setAttribute("role", "tooltip");
      tooltip.hidden = true;
      document.body.appendChild(tooltip);
    }
    return tooltip;
  }

  function showTooltip(el) {
    const label = el.dataset.localLabel;
    if (!label) return;
    const tip = ensureTooltip();
    tip.textContent = label;
    tip.hidden = false;
    tip.style.left = "0";
    tip.style.top = "-9999px";
    const target = el.getBoundingClientRect();
    const bubble = tip.getBoundingClientRect();
    const gap = 8;
    let left = target.left + target.width / 2 - bubble.width / 2;
    left = Math.max(
      gap,
      Math.min(left, window.innerWidth - bubble.width - gap),
    );
    tip.style.left = left + "px";
    tip.style.top = target.top - bubble.height - gap + "px";
  }

  function hideTooltip() {
    if (tooltip) tooltip.hidden = true;
  }

  function init() {
    hideTooltip();
    document.querySelectorAll("time[data-local-time]").forEach(function (el) {
      const date = new Date(el.dateTime);
      if (Number.isNaN(date.getTime())) return;
      const visible =
        el.dataset.localTime === "datetime" ? dateTimeFormat : dateFormat;
      el.textContent = visible.format(date);
      const timeLabel = labelTimeFormat.format(date);
      el.dataset.localLabel = timeLabel;
      el.setAttribute(
        "aria-label",
        labelDateFormat.format(date) + " at " + timeLabel,
      );
      if (el.dataset.dateTooltipBound === "1") return;
      el.dataset.dateTooltipBound = "1";
      el.addEventListener("mouseenter", function () {
        showTooltip(el);
      });
      el.addEventListener("mouseleave", hideTooltip);
    });
  }

  global.TcfReviewDates = { init };
  init();
})(window);
