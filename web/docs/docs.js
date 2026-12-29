// The menu on small screens, and the search.
const menu = document.querySelector(".side");
const open = document.querySelector(".open");
open.addEventListener("click", () => {
  const now = menu.classList.toggle("shown");
  open.setAttribute("aria-expanded", String(now));
});

const field = document.querySelector("#search");
const found = document.querySelector("#found");
const pages = document.querySelector("#pages");
let index;

// How well a part of a page fits the words: 0 if one of them is missing. A word counts for less in a long text.
export function score(part, words) {
  const [title, head, text] = [part.title, part.head, part.text].map((s) => s.toLowerCase());
  const weight = Math.min(1, 700 / text.length);
  let sum = 0;
  for (const word of words) {
    const here = (title.includes(word) ? 6 : 0) + (head.includes(word) ? 8 : 0) + weight * Math.min(3, text.split(word).length - 1);
    if (!here) return 0;
    sum += here;
  }
  return sum;
}

function row(part, words) {
  const item = document.createElement("li");
  const link = document.createElement("a");
  link.href = `${part.page}.html${part.at ? `#${part.at}` : ""}`;
  link.textContent = part.head ? `${part.title}: ${part.head}` : part.title;
  const text = document.createElement("p");
  const at = Math.max(0, part.text.toLowerCase().indexOf(words[0]) - 40);
  text.textContent = (at ? "…" : "") + part.text.slice(at, at + 130) + (part.text.length > at + 130 ? "…" : "");
  item.append(link, text);
  return item;
}

async function search() {
  const words = field.value.toLowerCase().split(/\s+/).filter(Boolean);
  found.hidden = !words.length;
  pages.hidden = words.length > 0;
  if (!words.length) return;
  index ??= fetch("search.json").then((answer) => answer.json());
  const parts = await index;
  const best = parts
    .map((part) => [score(part, words), part])
    .filter(([points]) => points)
    .sort((a, b) => b[0] - a[0])
    .slice(0, 12);
  if (best.length) found.replaceChildren(...best.map(([, part]) => row(part, words)));
  else {
    const none = document.createElement("li");
    none.textContent = "Nothing has all of these words. Try fewer.";
    found.replaceChildren(none);
  }
}
field.addEventListener("input", search);
field.addEventListener("keydown", (event) => {
  if (event.key === "Enter") found.querySelector("a")?.click();
  if (event.key === "Escape") {
    field.value = "";
    search();
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !/^(input|textarea)$/i.test(document.activeElement.tagName)) {
    event.preventDefault();
    menu.classList.add("shown");
    field.focus();
  }
});
