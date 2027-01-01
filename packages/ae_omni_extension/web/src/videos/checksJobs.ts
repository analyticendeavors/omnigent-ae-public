// Every job around the videos (2026-12-31, the owner's vote 3D): the list behind the Social tab's Settings. The Videos
// place itself names a job only while it is late or failed.

import { type Child, el, replaceIfChanged } from "../dom";
import { oneRead } from "../oneRead";
import { type Job, jobUrl, sentence, sinceWords } from "./checks";
import type { ChecksAdapter } from "./checksAdmin";
import { jobItemId, outLink } from "./checksList";

export interface JobsView {
  root: HTMLElement;
  /** On screen or not; turned on, it reads. */
  show(on: boolean): void;
  poll(): void;
  focus(): void;
  stop(): void;
}

const WORD: Record<Job["state"], string> = { ok: "on time", late: "late", failed: "failed", unknown: "not known" };
const TONE: Record<Job["state"], string> = { ok: "ok", late: "late", failed: "late", unknown: "muted" };

export function createJobs(adapter: ChecksAdapter, now: () => number): JobsView {
  let jobs: Job[] | null = null;
  let failed = false;
  const title = el("h3", { tabindex: "-1" }, "Jobs around the videos");
  const words = el("span", {});
  const body = el("div", {});
  const root = el("section", { class: "ls vc-jobs", hidden: true, "aria-label": "Jobs around the videos" }, el("div", { class: "vc-g" }, title, words), body);
  const reader = oneRead(
    adapter.jobs,
    (next) => {
      jobs = next;
      failed = false;
      draw();
    },
    () => {
      failed = true;
      draw();
    },
  );

  function rowNode(job: Job): HTMLElement {
    const run = jobUrl(job.url);
    const last = job.last_ok ? `Last good run ${sinceWords(job.last_ok, now())}` : "No good run yet";
    return el(
      "li",
      { class: "vc-job", "data-job": jobItemId(job) },
      el("i", { class: `ls-st is-${job.state === "ok" ? "ok" : job.state === "unknown" ? "unk" : "late"}`, "aria-hidden": "true" }),
      el("div", {}, el("b", {}, job.label), el("p", {}, `${last}${job.state === "late" || job.state === "failed" ? `. ${sentence(job.effect)}` : ""}`)),
      run ? outLink(run, "Open the run", "the run", job.label, "vp-lnk") : null,
      el("span", { class: `vp-w is-${TONE[job.state] ?? "muted"}` }, WORD[job.state] ?? WORD.unknown),
    );
  }

  function draw(): void {
    const bad = (jobs ?? []).filter((job) => job.state === "late" || job.state === "failed").length;
    words.textContent = !jobs?.length ? "" : bad ? `${bad} of ${jobs.length} ${bad === 1 ? "needs" : "need"} a look` : `${jobs.length} jobs`;
    const children: Child[] = [
      failed ? el("p", { class: "vp-nt", role: "status" }, jobs ? "The last read failed. This is what was read before." : "The jobs could not be read. They are tried again every minute.") : null,
      jobs?.length ? el("ul", { class: "vc-jbs" }, ...jobs.map(rowNode)) : failed ? null : el("p", { class: "vp-nt", role: "status" }, jobs ? "No jobs are known yet." : "Reading the jobs..."),
    ];
    replaceIfChanged(body, children);
  }

  return {
    root,
    show: (on) => {
      if (on === !root.hidden) return;
      root.hidden = !on;
      if (on) {
        draw();
        reader.poll();
      }
    },
    poll: () => {
      if (!root.hidden) reader.poll();
    },
    focus: () => {
      title.scrollIntoView?.({ block: "nearest" });
      title.focus({ preventScroll: true });
    },
    stop: reader.stop,
  };
}
