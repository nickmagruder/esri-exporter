export function colorModeScript(storageKey = 'color-mode') {
  // Sets `.dark` on <html> before the page paints. Use the toggle's storage key.
  // Not a client module, so a server layout can put the script in the head.
  const key = JSON.stringify(storageKey).replace(/</g, '\\u003c');
  return `(function(){var m;try{m=localStorage.getItem(${key})}catch(e){}var d=m==="dark"||(m!=="light"&&!!window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",d)})()`;
}
