"use client";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { Loading } from "@/components/ui";
import { ChatScreen } from "@/components/chat";

/** The "n" query value changes each time "New chat" is clicked, which remounts the screen and puts it back to its idle state. */
function Inner() {
  const n = useSearchParams().get("n");
  return <ChatScreen key={n ?? "first"} />;
}

export default function Page() {
  return <Suspense fallback={<Loading />}><Inner /></Suspense>;
}
