export function colorModeScript(storageKey = 'color-mode') {
  const key = JSON.stringify(storageKey).replace(/</g, '\\u003c');
  return `(function(){var m;try{m=localStorage.getItem(${key})}catch(e){}var d=m==="dark"||(m!=="light"&&!!window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",d)})()`;
}
