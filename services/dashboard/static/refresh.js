// Reload the page every 10 s so the live state shows up, unless the user is typing.
setInterval(() => {
  const active = document.activeElement;
  const typing = active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
  if (!typing) window.location.reload();
}, 10000);
