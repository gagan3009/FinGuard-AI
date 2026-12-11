/** Saves text as a file in the browser, using an object URL that is revoked straight away. */
export function saveText(filename: string, text: string, mime: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: mime }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

export const REPORT_FILE: Record<"md" | "html" | "json", { ext: string; mime: string }> = {
  md: { ext: "md", mime: "text/markdown;charset=utf-8" },
  html: { ext: "html", mime: "text/html;charset=utf-8" },
  json: { ext: "json", mime: "application/json;charset=utf-8" },
};
