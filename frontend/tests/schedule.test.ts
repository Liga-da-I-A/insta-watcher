import { describe, expect, it } from "vitest";
import {
  REEL_MAX_BYTES,
  byDay,
  captionStats,
  clock,
  cropFor,
  dayKey,
  defaultTime,
  errorText,
  fromInputs,
  isNineSixteen,
  isVideoFile,
  monthGrid,
  moveToDay,
  postProblem,
  rangeFor,
  toInputs,
  videoProblem,
  weekDays,
  type Calendar,
  type VideoFacts,
} from "@/lib/schedule";

describe("calendar grid", () => {
  it("covers the month in Sunday-first weeks", () => {
    const weeks = monthGrid(new Date(2026, 11, 17)); // December 2026 starts on a Tuesday
    expect(dayKey(weeks[0]![0]!)).toBe("2026-11-29");
    expect(weeks.every((w) => w.length === 7 && w[0]!.getDay() === 0)).toBe(true);
    const last = weeks[weeks.length - 1]!;
    expect(last.some((d) => dayKey(d) === "2026-12-31")).toBe(true);
    expect(last[6]!.getMonth()).toBe(0); // runs into January, then stops
  });

  it("asks the API for the whole visible range", () => {
    const { start, end } = rangeFor("week", new Date(2026, 11, 10, 15));
    expect(new Date(start).getTime()).toBe(new Date(2026, 11, 6).getTime());
    expect(new Date(end).getTime()).toBe(new Date(2026, 11, 13).getTime());
    expect(weekDays(new Date(2026, 11, 6)).map(dayKey)[0]).toBe("2026-12-06");
  });
});

describe("local date and time", () => {
  it("round-trips the inputs", () => {
    const iso = fromInputs("2026-12-10", "09:30")!;
    expect(toInputs(iso)).toEqual({ date: "2026-12-10", time: "09:30" });
    expect(fromInputs("2026-12-10", "")).toBeNull();
  });

  it("keeps the time of day when a post moves", () => {
    const iso = fromInputs("2026-12-10", "18:45")!;
    expect(toInputs(moveToDay(iso, "2026-12-12"))).toEqual({ date: "2026-12-12", time: "18:45" });
  });

  it("suggests the next hour today and noon on other days", () => {
    const now = new Date(2026, 11, 5, 14, 20);
    expect(defaultTime("2026-12-05", now)).toBe("15:00");
    expect(defaultTime("2026-12-08", now)).toBe("12:00");
  });
});

describe("caption and post checks", () => {
  it("counts hashtags and mentions like the API", () => {
    expect(captionStats("Olá #ia #ação e @liga.da.ia, mail a@b.com #")).toEqual({
      chars: 43,
      hashtags: 2,
      mentions: 1,
    });
  });

  it("names the first problem", () => {
    const now = new Date(2026, 11, 5, 12);
    const later = new Date(2026, 11, 6, 12).toISOString();
    expect(postProblem("", 0, later, now)).toBe("noMedia");
    expect(postProblem("", 11, later, now)).toBe("tooMany");
    expect(postProblem(Array(31).fill("#a").join(" "), 1, later, now)).toBe("hashtags");
    expect(postProblem("ok", 1, null, now)).toBe("noDate");
    expect(postProblem("ok", 1, new Date(2026, 11, 4).toISOString(), now)).toBe("past");
    expect(postProblem("ok", 3, later, now)).toBeNull();
  });

  it("checks the count against the chosen kind", () => {
    const now = new Date(2026, 11, 5, 12);
    const later = new Date(2026, 11, 6, 12).toISOString();
    expect(postProblem("ok", 2, later, now, "IMAGE")).toBe("photoOne");
    expect(postProblem("ok", 1, later, now, "CAROUSEL")).toBe("carouselFew");
    expect(postProblem("ok", 0, later, now, "REELS")).toBe("noVideo");
    expect(postProblem("ok", 1, later, now, "REELS")).toBeNull();
    expect(postProblem("ok", 1, later, now, "IMAGE")).toBeNull();
    expect(postProblem("ok", 2, later, now, "CAROUSEL")).toBeNull();
  });

  it("translates the API's errors and keeps unknown ones", () => {
    expect(errorText("PUBLIC_URL is not set: Meta cannot fetch the media")).toContain("PUBLIC_URL");
    expect(errorText("Meta refused: something new")).toBe("Meta refused: something new");
    expect(errorText("video larger than 300 MB")).toContain("300 MB");
    expect(errorText("video shorter than 3 seconds")).toContain("3 segundos");
    expect(errorText("video wider than 1920 px")).toContain("1080p");
    expect(errorText("Meta did not finish processing the media in 30 minutes")).toContain("30 minutos");
    expect(errorText("video upload is not available on Vercel")).toContain("Vercel");
  });
});

describe("reel video rules", () => {
  const good: VideoFacts = {
    type: "video/mp4",
    name: "reel.mp4",
    sizeBytes: 50 * 1024 * 1024,
    durationSec: 30,
    width: 1080,
    height: 1920,
  };

  it("accepts a regular vertical video", () => {
    expect(videoProblem(good)).toBeNull();
    expect(videoProblem({ ...good, type: "video/quicktime", name: "IMG_0001.MOV" })).toBeNull();
  });

  it("names the first rule a file breaks", () => {
    expect(videoProblem({ ...good, type: "video/webm", name: "a.webm" })).toBe("videoType");
    expect(videoProblem({ ...good, type: "image/gif", name: "a.gif" })).toBe("videoType");
    expect(videoProblem({ ...good, sizeBytes: REEL_MAX_BYTES + 1 })).toBe("videoHeavy");
    expect(videoProblem({ ...good, durationSec: 2.9 })).toBe("videoShort");
    expect(videoProblem({ ...good, durationSec: 15 * 60 + 1 })).toBe("videoLong");
    expect(videoProblem({ ...good, width: 2160, height: 3840 })).toBe("videoWide");
    expect(videoProblem({ ...good, width: 1000, height: 1 })).toBe("videoRatio");
  });

  it("leaves duration and size to the API when the browser cannot open the file", () => {
    expect(videoProblem({ ...good, durationSec: null, width: null, height: null })).toBeNull();
  });

  it("trusts the extension only when the browser gives no type", () => {
    expect(isVideoFile("", "clip.MOV")).toBe(true);
    expect(isVideoFile("", "clip.mkv")).toBe(false);
    expect(isVideoFile("application/octet-stream", "clip.mp4")).toBe(false);
  });

  it("recognises 9:16 within a small margin", () => {
    expect(isNineSixteen(1080, 1920)).toBe(true);
    expect(isNineSixteen(720, 1280)).toBe(true);
    expect(isNineSixteen(1080, 1350)).toBe(false);
    expect(isNineSixteen(0, 0)).toBe(false);
  });

  it("formats a duration as m:ss", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(7_400)).toBe("0:07");
    expect(clock(65_000)).toBe("1:05");
    expect(clock(15 * 60_000)).toBe("15:00");
  });
});

describe("crop", () => {
  it("crops tall photos to 4:5 and wide ones to 1.91:1, then caps the width", () => {
    expect(cropFor(3000, 4000)).toMatchObject({ sw: 3000, sh: 3750, width: 1440, height: 1800, cropped: true });
    const wide = cropFor(4000, 1000);
    expect(wide.sw).toBe(1910);
    expect(wide.sx).toBe(1045);
    expect(cropFor(1080, 1080)).toMatchObject({ width: 1080, height: 1080, cropped: false });
  });
});

describe("byDay", () => {
  it("groups by local day and places published posts on their publish day", () => {
    const at = (d: number, h: number) => new Date(2026, 11, d, h).toISOString();
    const post = (id: number, scheduled: string, status = "SCHEDULED", published: string | null = null) => ({
      id, kind: "IMAGE", caption: "", scheduled_at: scheduled, status, error: null, attempts: 0,
      permalink: null, published_at: published, media: [], editable: status === "SCHEDULED",
      share_to_feed: true, thumb_offset_ms: null,
    });
    const calendar: Calendar = {
      can_publish: true,
      posts: [post(1, at(10, 18)), post(2, at(10, 9)), post(3, at(9, 9), "PUBLISHED", at(11, 8))],
      published: [{ media_id: "m", posted_at: at(10, 12), media_type: "IMAGE", caption: null, permalink: null, thumbnail_url: null }],
    };
    const days = byDay(calendar);
    expect(days.get("2026-12-10")!.map((i) => (i.kind === "scheduled" ? i.post.id : "m"))).toEqual([2, "m", 1]);
    expect(days.get("2026-12-11")!.length).toBe(1);
    expect(days.has("2026-12-09")).toBe(false);
  });
});
