// A post one sent comes back with the reply itself (out of band), so it shows at once even when
// the live stream is down; the same post arriving over the stream afterwards is not added twice.
document.addEventListener("htmx:sseBeforeMessage", (e) => {
  const m = /id="(post-\d+)"/.exec((e.detail && e.detail.data) || "");
  if (m && document.getElementById(m[1])) e.preventDefault();
});
