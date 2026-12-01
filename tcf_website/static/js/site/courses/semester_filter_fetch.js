(function (global) {
  const ANCHOR = "semester-filter";

  function reloadAtFilter(url) {
    url.hash = ANCHOR;
    window.location.assign(url.toString());
  }

  /**
   * @param {{
   *   selectId: string,
   *   dataId: string,
   *   swapIds: string[],
   *   onData: (data: object) => void,
   *   onSwap?: () => void,
   * }} opts
   */
  function init(opts) {
    const select = document.getElementById(opts.selectId);
    if (!select) {
      return;
    }
    let controller = null;

    function semesterFromUrl(url) {
      return url.searchParams.get("semester") || "";
    }

    select.dataset.current = semesterFromUrl(new URL(window.location.href));

    function urlForSemester(semester) {
      const url = new URL(window.location.href);
      url.searchParams.delete("page");
      if (semester) {
        url.searchParams.set("semester", semester);
      } else {
        url.searchParams.delete("semester");
      }
      return url;
    }

    async function load(url, push) {
      if (document.body.dataset.userAuthenticated !== "true") {
        reloadAtFilter(url);
        return;
      }

      if (controller) {
        controller.abort();
      }
      controller = new AbortController();
      const signal = controller.signal;
      const fetchUrl = url.pathname + url.search;

      select.disabled = true;
      try {
        let res;
        if (global.TcfHttp && global.TcfHttp.fetchHtml) {
          res = await global.TcfHttp.fetchHtml(fetchUrl, { signal });
        } else {
          res = await fetch(fetchUrl, {
            credentials: "same-origin",
            headers: { "X-Requested-With": "XMLHttpRequest" },
            signal,
          });
        }
        if (!res.ok) {
          throw new Error("Failed to load semester.");
        }
        const html = await res.text();
        const doc = new DOMParser().parseFromString(html, "text/html");
        const nextData = doc.getElementById(opts.dataId);
        const nextRegions = opts.swapIds.map(function (id) {
          return [document.getElementById(id), doc.getElementById(id)];
        });
        if (
          !nextData ||
          nextRegions.some(function (pair) {
            return !pair[0] || !pair[1];
          })
        ) {
          throw new Error("Missing semester content.");
        }

        nextRegions.forEach(function (pair) {
          pair[0].innerHTML = pair[1].innerHTML;
        });
        const currentData = document.getElementById(opts.dataId);
        if (currentData) {
          currentData.textContent = nextData.textContent;
        }
        opts.onData(JSON.parse(nextData.textContent));
        if (opts.onSwap) {
          opts.onSwap();
        }

        const semester = semesterFromUrl(url);
        select.value = semester;
        select.dataset.current = semester;
        if (push) {
          history.pushState({}, "", url.pathname + url.search + url.hash);
        }
      } catch (err) {
        if (err && err.name === "AbortError") {
          return;
        }
        reloadAtFilter(url);
      } finally {
        if (controller && controller.signal === signal) {
          controller = null;
          select.disabled = false;
        }
      }
    }

    select.addEventListener("change", function () {
      load(urlForSemester(select.value), true);
    });

    window.addEventListener("popstate", function () {
      const url = new URL(window.location.href);
      if (semesterFromUrl(url) === (select.dataset.current || "")) {
        return;
      }
      load(url, false);
    });
  }

  global.TcfSemesterFilterFetch = { init };
})(window);
