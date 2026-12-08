"use client";

import { useEffect, useId, useRef, useState, type ChangeEvent } from "react";
import useSWR from "swr";
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  ExternalIcon,
  PlayIcon,
  PlusIcon,
  TrashIcon,
} from "@/components/icons";
import {
  Button,
  ConfirmDialog,
  Field,
  IconButton,
  Pill,
  ToggleCard,
  buttonClass,
  inputClass,
} from "@/components/ui";
import { ApiCallError, parseApiError } from "@/lib/api-error";
import { browserApi, unwrap } from "@/lib/api.client";
import { dateTime } from "@/lib/format";
import { ImagePrepError, prepareImage } from "@/lib/image-prep";
import { messages } from "@/lib/messages";
import {
  CAPTION_MAX,
  CAROUSEL_MAX,
  PROBLEMS,
  captionStats,
  clock,
  dayKey,
  defaultTime,
  errorText,
  fromInputs,
  isNineSixteen,
  isVideo,
  mediaUrl,
  postProblem,
  statusOf,
  toInputs,
  videoProblem,
  type Media as ApiMedia,
  type PostKind,
  type ScheduledPost,
} from "@/lib/schedule";
import { probeVideo, uploadVideo } from "@/lib/video-prep";

const t = messages.schedule;
const e = t.editor;
const KINDS: PostKind[] = ["IMAGE", "CAROUSEL", "REELS"];

export type EditorTarget = { mode: "new"; day: string } | { mode: "edit"; post: ScheduledPost };

type Media = { id: number; width: number; height: number; cropped?: boolean };
/** The reel's video. localUrl: the picked file itself, played before (and after) the upload. */
type Video = ApiMedia & { localUrl?: string };
type VideoJob = { phase: "checking" } | { phase: "uploading"; percent: number } | null;
type Confirm = "delete" | "publish" | "duplicate" | null;

function messageOf(error: unknown): string {
  if (error instanceof ApiCallError || error instanceof ImagePrepError) {
    return errorText(error.message);
  }
  return messages.common.loadFailed;
}

async function uploadImage(blob: Blob): Promise<Media> {
  let response: Response;
  try {
    response = await fetch("/api/bff/api/v1/schedule/media", {
      method: "POST",
      headers: { "Content-Type": "image/jpeg" },
      body: blob,
    });
  } catch {
    throw new ApiCallError({ code: "network", message: messages.common.loadFailed, fields: {} }, 0);
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new ApiCallError(parseApiError(body), response.status);
  return body as Media;
}

/** The post as it will look in the feed. Dark in both themes, like the phone preview. */
function Preview({ media, caption, account }: { media: Media[]; caption: string; account: string }) {
  const [index, setIndex] = useState(0);
  const current = media[Math.min(index, media.length - 1)];
  const [expanded, setExpanded] = useState(false);
  const long = caption.length > 125;
  return (
    <div className="overflow-hidden rounded-2xl bg-neutral-950 text-neutral-100">
      <div className="flex items-center gap-2.5 px-3 py-2.5">
        <span className="grid size-7 place-items-center rounded-full bg-neutral-700 text-xs font-semibold uppercase ring-2 ring-rose-400/80">
          {account.charAt(0)}
        </span>
        <span className="text-sm font-semibold">{account}</span>
      </div>
      <div
        className="relative bg-neutral-800"
        style={{ aspectRatio: current ? `${current.width} / ${current.height}` : "4 / 5" }}
      >
        {current ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={mediaUrl(current.id)} alt="" className="absolute inset-0 size-full object-cover" />
        ) : null}
        {media.length > 1 ? (
          <>
            <span className="absolute top-2 right-2 rounded-full bg-black/60 px-2 py-0.5 text-xs">
              {Math.min(index, media.length - 1) + 1}/{media.length}
            </span>
            {index > 0 ? (
              <button
                type="button"
                aria-label={t.previous}
                onClick={() => setIndex(index - 1)}
                className="absolute top-1/2 left-2 grid size-7 -translate-y-1/2 place-items-center rounded-full bg-white/80 text-neutral-900"
              >
                <ChevronLeftIcon size={16} />
              </button>
            ) : null}
            {index < media.length - 1 ? (
              <button
                type="button"
                aria-label={t.next}
                onClick={() => setIndex(index + 1)}
                className="absolute top-1/2 right-2 grid size-7 -translate-y-1/2 place-items-center rounded-full bg-white/80 text-neutral-900"
              >
                <ChevronRightIcon size={16} />
              </button>
            ) : null}
          </>
        ) : null}
      </div>
      {media.length > 1 ? (
        <div className="flex justify-center gap-1 pt-2.5" aria-hidden>
          {media.map((m, i) => (
            <span
              key={m.id}
              className={`size-1.5 rounded-full ${i === Math.min(index, media.length - 1) ? "bg-sky-400" : "bg-neutral-600"}`}
            />
          ))}
        </div>
      ) : null}
      <p className="px-3 pt-2.5 pb-3.5 text-sm break-words whitespace-pre-line">
        <span className="font-semibold">{account}</span>{" "}
        {long && !expanded ? (
          <>
            {caption.slice(0, 125)}…{" "}
            <button type="button" onClick={() => setExpanded(true)} className="text-neutral-400">
              mais
            </button>
          </>
        ) : (
          caption
        )}
      </p>
    </div>
  );
}

const videoSrc = (video: Video) => video.localUrl ?? mediaUrl(video.id);

/** The reel as it shows in the Reels tab: vertical, playing, the caption over the video.
 * Dark in both themes, like the feed preview. */
function ReelPreview({
  video,
  caption,
  account,
  onPlayable,
}: {
  video: Video | null;
  caption: string;
  account: string;
  onPlayable: (playable: boolean) => void;
}) {
  return (
    <div className="relative aspect-[9/16] overflow-hidden rounded-2xl bg-neutral-950 text-neutral-100">
      {video ? (
        <video
          key={videoSrc(video)}
          src={videoSrc(video)}
          autoPlay
          muted
          loop
          playsInline
          onLoadedData={() => onPlayable(true)}
          onError={() => onPlayable(false)}
          className="absolute inset-0 size-full object-contain"
        />
      ) : (
        <span className="absolute inset-0 grid place-items-center text-neutral-500">
          <PlayIcon size={36} />
        </span>
      )}
      <span className="absolute top-2.5 left-3 text-sm font-semibold drop-shadow">{t.reel}</span>
      <div className="absolute inset-x-0 bottom-0 bg-black/45 px-3 pt-2.5 pb-3">
        <p className="flex items-center gap-2 text-sm font-semibold">
          <span className="grid size-6 place-items-center rounded-full bg-neutral-700 text-[11px] uppercase ring-2 ring-rose-400/80">
            {account.charAt(0)}
          </span>
          {account}
        </p>
        {caption ? <p className="mt-1.5 line-clamp-2 text-sm break-words">{caption}</p> : null}
      </div>
    </div>
  );
}

/** The frame Instagram will use as the cover, from the same file, paused at the offset. */
function CoverFrame({ video, at }: { video: Video; at: number }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const element = ref.current;
    if (element && element.readyState >= 1) element.currentTime = at / 1000;
  }, [at]);
  return (
    <video
      ref={ref}
      src={videoSrc(video)}
      muted
      playsInline
      preload="auto"
      onLoadedMetadata={(event) => {
        event.currentTarget.currentTime = at / 1000;
      }}
      className="aspect-[9/16] w-16 shrink-0 rounded-md bg-neutral-950 object-contain"
    />
  );
}

export function PostEditor({
  target,
  videoUploads,
  onClose,
  onDone,
}: {
  target: EditorTarget;
  /** False with the dashboard on Vercel: a function cannot take a video's body. */
  videoUploads: boolean;
  onClose: () => void;
  onDone: (message: string) => void | Promise<void>;
}) {
  const existing = target.mode === "edit" ? target.post : null;
  const initial = existing
    ? toInputs(existing.scheduled_at)
    : { date: target.mode === "new" ? target.day : dayKey(new Date()), time: "" };
  const initialMedia = existing?.media ?? [];

  const [kind, setKind] = useState<PostKind>(
    KINDS.includes(existing?.kind as PostKind) ? (existing!.kind as PostKind) : "IMAGE",
  );
  // Photos and the video are kept apart, so switching the kind back and forth loses nothing.
  const [media, setMedia] = useState<Media[]>(initialMedia.filter((m) => !isVideo(m)));
  const [video, setVideo] = useState<Video | null>(initialMedia.find(isVideo) ?? null);
  const [shareToFeed, setShareToFeed] = useState(existing?.share_to_feed ?? true);
  const [coverMs, setCoverMs] = useState<number | null>(existing?.thumb_offset_ms ?? null);
  const [videoJob, setVideoJob] = useState<VideoJob>(null);
  const [playable, setPlayable] = useState(true);
  const [caption, setCaption] = useState(existing?.caption ?? "");
  const [date, setDate] = useState(initial.date);
  const [time, setTime] = useState(initial.time || defaultTime(initial.date));
  const [preparing, setPreparing] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [tried, setTried] = useState(false);

  const ref = useRef<HTMLDialogElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const videoFileRef = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const account = useSWR("account", () => unwrap(browserApi.GET("/api/v1/account")), {
    revalidateOnFocus: false,
  });

  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);

  // The local copy of a picked video lives until it is replaced or the editor closes.
  const localUrl = video?.localUrl;
  useEffect(() => () => {
    if (localUrl) URL.revokeObjectURL(localUrl);
  }, [localUrl]);

  const status = existing ? existing.status : "NEW";
  const editable = existing ? existing.editable : true;
  const unconfirmed = status === "UNCONFIRMED";
  const scheduledAt = fromInputs(date, time);
  const reel = kind === "REELS";
  const chosen: { id: number }[] = reel ? (video ? [video] : []) : media;
  const problem = postProblem(caption, chosen.length, scheduledAt, new Date(), kind);
  const busy = preparing > 0 || videoJob !== null;
  const stats = captionStats(caption);
  const today = dayKey(new Date());

  async function addFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []).slice(0, CAROUSEL_MAX - media.length);
    event.target.value = "";
    if (!files.length) return;
    setError(null);
    setPreparing(files.length);
    let count = media.length;
    // One at a time, so the carousel keeps the order the files were picked in.
    for (const file of files) {
      try {
        const { blob, cropped } = await prepareImage(file);
        const uploaded = await uploadImage(blob);
        setMedia((current) => [...current, { ...uploaded, cropped }]);
        count += 1;
      } catch (err) {
        setError(messageOf(err));
      } finally {
        setPreparing((n) => n - 1);
      }
    }
    // More than one picture is a carousel.
    if (count > 1) setKind((current) => (current === "IMAGE" ? "CAROUSEL" : current));
  }

  function removeImage(id: number) {
    const next = media.filter((m) => m.id !== id);
    setMedia(next);
    if (next.length === 1 && kind === "CAROUSEL") setKind("IMAGE");
  }

  async function pickVideo(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setError(null);
    setVideoJob({ phase: "checking" });
    let local: string | undefined;
    try {
      const facts = await probeVideo(file);
      const broken = videoProblem(facts);
      if (broken) {
        setError(t.videoProblems[broken](file.name));
        return;
      }
      setPlayable(facts.durationSec !== null);
      local = URL.createObjectURL(file);
      setVideoJob({ phase: "uploading", percent: 0 });
      const uploaded = await uploadVideo(file, (percent) =>
        setVideoJob({ phase: "uploading", percent }),
      );
      setVideo({ ...uploaded, localUrl: local });
      local = undefined; // owned by the state now
      setCoverMs(null);
    } catch (err) {
      setError(messageOf(err));
    } finally {
      if (local) URL.revokeObjectURL(local);
      setVideoJob(null);
    }
  }

  function moveMedia(index: number, step: -1 | 1) {
    setMedia((current) => {
      const next = [...current];
      const [item] = next.splice(index, 1);
      next.splice(index + step, 0, item!);
      return next;
    });
  }

  async function run(action: () => Promise<unknown>, done: string) {
    setPending(true);
    setError(null);
    try {
      await action();
      await onDone(done);
    } catch (err) {
      setError(messageOf(err));
      setConfirm(null);
    } finally {
      setPending(false);
    }
  }

  function save(now: boolean) {
    setTried(true);
    const at = now ? new Date().toISOString() : scheduledAt;
    const blocking = now ? postProblem(caption, chosen.length, at, new Date(), kind) : problem;
    if (blocking || !at) return;
    const body = {
      kind,
      caption,
      scheduled_at: at,
      media_ids: chosen.map((m) => m.id),
      share_to_feed: shareToFeed,
      thumb_offset_ms: reel ? coverMs : null,
    };
    const done = now ? t.queued : existing ? t.saved : t.created;
    void run(
      () =>
        unwrap(
          existing
            ? browserApi.PATCH("/api/v1/schedule/posts/{post_id}", {
                params: { path: { post_id: existing.id } },
                body,
              })
            : browserApi.POST("/api/v1/schedule/posts", { body }),
        ),
      done,
    );
  }

  function remove() {
    if (!existing) return;
    void run(
      () =>
        unwrap(
          browserApi.DELETE("/api/v1/schedule/posts/{post_id}", {
            params: { path: { post_id: existing.id } },
          }),
        ),
      t.deleted,
    );
  }

  function publishAnyway() {
    if (!existing) return;
    void run(
      () =>
        unwrap(
          browserApi.POST("/api/v1/schedule/posts/{post_id}/publish-now", {
            params: { path: { post_id: existing.id } },
            body: { accept_duplicate_risk: true },
          }),
        ),
      t.queued,
    );
  }

  async function verify() {
    if (!existing) return;
    setPending(true);
    setError(null);
    try {
      const result = await unwrap(
        browserApi.POST("/api/v1/schedule/posts/{post_id}/verify", {
          params: { path: { post_id: existing.id } },
        }),
      );
      if (result.found) await onDone(t.verifiedFound);
      else setError(t.verifiedMissing);
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setPending(false);
    }
  }

  const badge = existing ? statusOf(existing.status) : null;
  const heading = !existing ? e.newTitle : editable ? e.editTitle : e.viewTitle;
  const readOnlyNote =
    status === "PUBLISHED" ? e.readOnlyPublished : status === "PUBLISHING" ? e.readOnlyPublishing : null;

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        if (!pending && !videoJob) onClose();
      }}
      className="m-auto max-h-[94vh] w-[min(96vw,62rem)] overflow-y-auto rounded-xl border border-line bg-surface p-0 text-fg shadow-card backdrop:bg-black/50"
    >
      <div className="flex items-center justify-between gap-3 border-b border-line px-6 py-4">
        <div className="flex flex-wrap items-center gap-3">
          <h2 id={titleId} className="text-lg font-bold">
            {heading}
          </h2>
          {badge ? (
            <Pill tone={badge.tone} dot>
              {badge.label}
            </Pill>
          ) : null}
        </div>
        <Button variant="ghost" onClick={onClose} disabled={pending || videoJob !== null}>
          {messages.common.close}
        </Button>
      </div>

      <div className="grid gap-8 px-6 py-6 md:grid-cols-[1fr_17rem]">
        <div className="space-y-6">
          {existing?.error && status !== "PUBLISHED" ? (
            <p role="alert" className="rounded-lg bg-fail-soft px-4 py-3 text-sm font-medium text-fail">
              {errorText(existing.error)}
              {existing.attempts > 0 ? (
                <span className="mt-1 block font-normal opacity-80">
                  {e.attempts(existing.attempts)}
                </span>
              ) : null}
            </p>
          ) : null}
          {readOnlyNote ? (
            <p className="rounded-lg bg-surface-2 px-4 py-3 text-sm text-muted">{readOnlyNote}</p>
          ) : null}

          <div>
            <h3 className="text-sm font-semibold" id={`${titleId}-kind`}>
              {e.kind}
            </h3>
            <div
              role="radiogroup"
              aria-labelledby={`${titleId}-kind`}
              className="mt-2 inline-flex rounded-lg bg-surface-2 p-1"
            >
              {KINDS.map((option) => (
                <button
                  key={option}
                  type="button"
                  role="radio"
                  aria-checked={kind === option}
                  disabled={!editable || busy}
                  onClick={() => setKind(option)}
                  className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-semibold transition-colors disabled:cursor-not-allowed ${
                    kind === option ? "bg-surface text-fg shadow-card" : "text-muted hover:text-fg"
                  }`}
                >
                  {option === "REELS" ? <PlayIcon size={14} /> : null}
                  {e.kinds[option]}
                </button>
              ))}
            </div>
          </div>

          {reel ? (
            <section className="space-y-3">
              <div>
                <h3 className="text-sm font-semibold">{e.video}</h3>
                {editable ? <p className="mt-0.5 text-sm text-muted">{e.videoHint}</p> : null}
              </div>
              {editable && !videoUploads ? (
                <p className="rounded-lg bg-wait-soft px-4 py-3 text-sm font-medium text-wait">
                  {e.noVideoUploads}
                </p>
              ) : null}
              {video ? (
                <p className="text-sm text-muted tabular-nums">
                  {e.videoInfo(
                    clock(video.duration_ms ?? 0),
                    video.width,
                    video.height,
                    (video.size_bytes / (1024 * 1024)).toFixed(1),
                  )}
                </p>
              ) : null}
              {video && !isNineSixteen(video.width, video.height) ? (
                <p className="rounded-lg bg-wait-soft px-4 py-3 text-sm text-wait">{e.notNineSixteen}</p>
              ) : null}
              {video && !playable ? <p className="text-sm text-muted">{e.noBrowserPreview}</p> : null}
              {editable && videoUploads ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Button onClick={() => videoFileRef.current?.click()} disabled={busy || pending}>
                    <PlusIcon size={16} />
                    {video ? e.replaceVideo : e.addVideo}
                  </Button>
                  {video ? (
                    <Button
                      variant="ghost"
                      onClick={() => {
                        setVideo(null);
                        setCoverMs(null);
                      }}
                      disabled={busy || pending}
                    >
                      <TrashIcon size={16} />
                      {e.removeVideo}
                    </Button>
                  ) : null}
                  <input
                    ref={videoFileRef}
                    type="file"
                    accept="video/mp4,video/quicktime,.mp4,.m4v,.mov"
                    onChange={pickVideo}
                    className="sr-only"
                    tabIndex={-1}
                    aria-hidden
                  />
                </div>
              ) : null}
              {videoJob ? (
                <div role="status" className="space-y-1.5">
                  <p className="text-sm font-medium">
                    {videoJob.phase === "checking" ? e.checkingVideo : e.uploading(videoJob.percent)}
                  </p>
                  {videoJob.phase === "uploading" ? (
                    <div className="h-2 overflow-hidden rounded-full bg-surface-2">
                      <div
                        className="h-full rounded-full bg-accent transition-[width]"
                        style={{ width: `${videoJob.percent}%` }}
                      />
                    </div>
                  ) : null}
                  <p className="text-xs text-muted">{e.uploadingNote}</p>
                </div>
              ) : null}
              {tried && problem === "noVideo" ? (
                <p className="text-sm text-fail">{PROBLEMS.noVideo}</p>
              ) : null}
              {video ? (
                <>
                  <ToggleCard
                    title={e.shareToFeed}
                    description={e.shareToFeedHint}
                    checked={shareToFeed}
                    onChange={(next) => {
                      if (editable) setShareToFeed(next);
                    }}
                  />
                  <div className="flex items-end gap-3">
                    <CoverFrame video={video} at={coverMs ?? 0} />
                    <div className="min-w-0 flex-1">
                      <Field label={e.cover} hint={e.coverHint(clock(coverMs ?? 0))}>
                        {(props) => (
                          <input
                            {...props}
                            type="range"
                            min={0}
                            max={video.duration_ms ?? 0}
                            step={100}
                            value={coverMs ?? 0}
                            disabled={!editable}
                            onChange={(event) => setCoverMs(Number(event.target.value) || null)}
                            className="w-full"
                          />
                        )}
                      </Field>
                      {editable && coverMs ? (
                        <button
                          type="button"
                          onClick={() => setCoverMs(null)}
                          className="mt-1 text-sm font-semibold text-accent hover:underline"
                        >
                          {e.coverFirst}
                        </button>
                      ) : null}
                    </div>
                  </div>
                </>
              ) : null}
            </section>
          ) : (
          <section>
            <h3 className="text-sm font-semibold">{e.media}</h3>
            {editable ? <p className="mt-0.5 text-sm text-muted">{e.mediaHint}</p> : null}
            <ol className="mt-3 grid grid-cols-3 gap-2 sm:grid-cols-5">
              {media.map((item, index) => (
                <li key={item.id} className="group relative aspect-square overflow-hidden rounded-lg bg-surface-2">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={mediaUrl(item.id)} alt="" className="size-full object-cover" />
                  <span className="absolute top-1 left-1 grid size-5 place-items-center rounded-full bg-black/60 text-[11px] font-semibold text-white">
                    {index + 1}
                  </span>
                  {item.cropped ? (
                    <span className="absolute right-1 bottom-1 left-1 truncate rounded bg-black/60 px-1 text-[10px] text-white" title={e.cropped}>
                      {e.cropped}
                    </span>
                  ) : null}
                  {editable ? (
                    <div className="absolute top-1 right-1 flex gap-0.5 opacity-100 md:opacity-0 md:group-focus-within:opacity-100 md:group-hover:opacity-100">
                      {index > 0 ? (
                        <IconButton
                          label={e.moveLeft}
                          onClick={() => moveMedia(index, -1)}
                          className="size-6! bg-black/60 text-white! hover:bg-black/80"
                        >
                          <ChevronLeftIcon size={14} />
                        </IconButton>
                      ) : null}
                      {index < media.length - 1 ? (
                        <IconButton
                          label={e.moveRight}
                          onClick={() => moveMedia(index, 1)}
                          className="size-6! bg-black/60 text-white! hover:bg-black/80"
                        >
                          <ChevronRightIcon size={14} />
                        </IconButton>
                      ) : null}
                      <IconButton
                        label={e.remove}
                        onClick={() => removeImage(item.id)}
                        className="size-6! bg-black/60 text-white! hover:bg-black/80"
                      >
                        <TrashIcon size={14} />
                      </IconButton>
                    </div>
                  ) : null}
                </li>
              ))}
              {editable && media.length + preparing < CAROUSEL_MAX ? (
                <li>
                  <button
                    type="button"
                    onClick={() => fileRef.current?.click()}
                    disabled={preparing > 0}
                    className="grid aspect-square w-full place-items-center rounded-lg border-2 border-dashed border-line text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-60"
                  >
                    <span className="flex flex-col items-center gap-1 px-2 text-center text-xs font-semibold">
                      <PlusIcon size={20} />
                      {preparing > 0 ? e.preparing(preparing) : e.add}
                    </span>
                  </button>
                  <input
                    ref={fileRef}
                    type="file"
                    accept="image/*"
                    multiple
                    onChange={addFiles}
                    className="sr-only"
                    tabIndex={-1}
                    aria-hidden
                  />
                </li>
              ) : null}
            </ol>
            {tried &&
            (problem === "noMedia" ||
              problem === "tooMany" ||
              problem === "photoOne" ||
              problem === "carouselFew") ? (
              <p className="mt-1.5 text-sm text-fail">{PROBLEMS[problem]}</p>
            ) : null}
          </section>
          )}

          <Field
            label={e.caption}
            hint={e.captionCount(stats.chars, CAPTION_MAX, stats.hashtags, stats.mentions)}
            error={
              tried && (problem === "captionLong" || problem === "hashtags" || problem === "mentions")
                ? PROBLEMS[problem]
                : undefined
            }
          >
            {(props) => (
              <textarea
                {...props}
                rows={6}
                value={caption}
                readOnly={!editable}
                onChange={(event) => setCaption(event.target.value)}
                className={`${inputClass} resize-y`}
              />
            )}
          </Field>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label={e.date}
              error={tried && (problem === "noDate" || problem === "past") ? PROBLEMS[problem] : undefined}
            >
              {(props) => (
                <input
                  {...props}
                  type="date"
                  min={editable ? today : undefined}
                  value={date}
                  readOnly={!editable}
                  onChange={(event) => setDate(event.target.value)}
                  className={inputClass}
                />
              )}
            </Field>
            <Field label={e.time}>
              {(props) => (
                <input
                  {...props}
                  type="time"
                  value={time}
                  readOnly={!editable}
                  onChange={(event) => setTime(event.target.value)}
                  className={inputClass}
                />
              )}
            </Field>
          </div>
          {existing?.published_at ? (
            <p className="text-sm text-muted">
              {t.status.PUBLISHED}: {dateTime(existing.published_at)}
            </p>
          ) : null}
          {error ? (
            <p role="alert" className="rounded-lg bg-fail-soft px-4 py-3 text-sm font-medium text-fail">
              {error}
            </p>
          ) : null}
        </div>

        <aside className="space-y-2">
          <h3 className="text-sm font-semibold">{e.preview}</h3>
          {reel ? (
            <>
              <ReelPreview
                video={video}
                caption={caption}
                account={account.data?.username ?? e.yourAccount}
                onPlayable={setPlayable}
              />
              <p className="text-xs text-muted">{e.reelProcessing}</p>
            </>
          ) : (
            <Preview media={media} caption={caption} account={account.data?.username ?? e.yourAccount} />
          )}
        </aside>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-6 py-4">
        <div>
          {existing && status !== "PUBLISHING" ? (
            <Button variant="danger" onClick={() => setConfirm("delete")} disabled={pending}>
              <TrashIcon size={16} />
              {e.removePost}
            </Button>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {existing?.permalink ? (
            <a href={existing.permalink} target="_blank" rel="noreferrer" className={buttonClass("secondary")}>
              <ExternalIcon size={16} />
              {e.open}
            </a>
          ) : null}
          {unconfirmed ? (
            <>
              <Button onClick={() => setConfirm("duplicate")} disabled={pending}>
                {e.publishAnyway}
              </Button>
              <Button variant="primary" onClick={() => void verify()} disabled={pending}>
                {pending ? e.verifying : e.verify}
              </Button>
            </>
          ) : null}
          {editable ? (
            <>
              <Button
                onClick={() => {
                  setTried(true);
                  const now = new Date();
                  if (!postProblem(caption, chosen.length, now.toISOString(), now, kind)) {
                    setConfirm("publish");
                  }
                }}
                disabled={pending || busy}
              >
                {e.publishNow}
              </Button>
              <Button variant="primary" onClick={() => save(false)} disabled={pending || busy}>
                {pending ? messages.common.saving : existing ? e.save : e.schedule}
              </Button>
            </>
          ) : null}
        </div>
      </div>

      <ConfirmDialog
        open={confirm === "delete"}
        title={e.confirmDeleteTitle}
        confirmLabel={e.removePost}
        pending={pending}
        onConfirm={remove}
        onCancel={() => setConfirm(null)}
      >
        <p>{status === "PUBLISHED" ? e.confirmDeletePublished : e.confirmDelete}</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm === "publish"}
        title={e.confirmPublishTitle}
        confirmLabel={e.publishNow}
        confirmVariant="primary"
        pending={pending}
        onConfirm={() => save(true)}
        onCancel={() => setConfirm(null)}
      >
        <p>{reel ? e.confirmPublishReel : e.confirmPublish}</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm === "duplicate"}
        title={e.confirmDuplicateTitle}
        confirmLabel={e.publishAnyway}
        pending={pending}
        onConfirm={publishAnyway}
        onCancel={() => setConfirm(null)}
      >
        <p>{e.confirmDuplicate}</p>
      </ConfirmDialog>
    </dialog>
  );
}
