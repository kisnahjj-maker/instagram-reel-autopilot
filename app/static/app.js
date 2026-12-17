/* Global JS: CSRF header injection for htmx + flash helpers */
(function () {
  function getCookie(name) {
    const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
    return m ? decodeURIComponent(m[1]) : "";
  }

  // htmx: attach CSRF header to every request
  document.addEventListener("htmx:configRequest", function (e) {
    const tok = getCookie("csrftoken");
    if (tok) e.detail.headers["X-CSRF-Token"] = tok;
  });

  // Server may respond to htmx with HX-Redirect for auth failures
  document.addEventListener("htmx:responseError", function (e) {
    const target = e.detail && e.detail.xhr
      ? e.detail.xhr.getResponseHeader("HX-Redirect")
      : null;
    if (target) window.location.href = target;
  });
})();
