import type React from "react";
import {useEffect, useState} from "react";
import {useSuspenseQuery} from "@tanstack/react-query";
import {brandQueryOptions} from "client/api/brand.js";
import {useTransport} from "@connectrpc/connect-query";

const quips = (siteName: string) => [
  "No chickens were harmed in the making of this leaderboard.",
  "The chickens believe in you. Probably.",
  "Chickens spectate every round. They've seen things.",
  "Fun fact: chickens have a higher survival rate than most players.",
  "The chicken knows your true rank. It judges silently.",
  "Somewhere on Inferno, a chicken just witnessed your whiff.",
  "Powered by free-range matchmaking.",
  "Bawk bawk. That's chicken for 'git gud'.",
  "The chicken remembers every teamkill.",
  "Even the chickens have better crosshair placement.",
  "The chicken has 400 hours and a better K/D than you.",
  "Chickens don't peek mid. Be more like chickens.",
  "The chicken would have held that angle.",
  `${siteName}: where the MMR is made up and the chickens don't matter.`,
  "Your spray pattern looks like a chicken drew it.",
  "Chickens don't bait. Take notes.",
  "That flash was so bad, even the chickens looked away in time.",
  "The chicken is currently reviewing your demo. Verdict: yikes.",
  "A moment of silence for every chicken caught in a molotov.",
  "The chicken just solo'd B site. Where were you?",
  "The chicken doesn't know what a defuse kit is. The chicken is just here for the vibes.",
];

export function Footer(): React.JSX.Element {
  const [quip, setQuip] = useState("");
  const transport = useTransport();
  const {data: {siteName}} = useSuspenseQuery(brandQueryOptions(transport));

  useEffect(() => {
    const choices = quips(siteName);
    setQuip(choices[Math.floor(Math.random() * choices.length)]);
  }, [siteName]);

  return (
      <footer className="max-w-7xl mx-auto mt-auto pt-16 pb-4 text-center text-slate-500 text-sm">
        <div className="flex items-center justify-center gap-2 mb-1">
          <span
              className="opacity-50 hover:opacity-100 hover:scale-125 transition-all duration-300 cursor-pointer inline-block">
            🐔
          </span>
          <p className="italic">{quip}</p>
        </div>
        <p>&copy; {new Date().getFullYear()} {siteName}</p>
      </footer>
  );
}
