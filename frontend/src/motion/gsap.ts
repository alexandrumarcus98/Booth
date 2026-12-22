import { gsap } from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { useGSAP } from '@gsap/react';

import { prefersReducedMotion } from './reducedMotion';

// Register once. Components import from here, never from 'gsap' directly,
// so plugins are always registered before first use.
gsap.registerPlugin(ScrollTrigger, useGSAP);

export { gsap, ScrollTrigger, useGSAP, prefersReducedMotion };

export const EASE_OUT = 'expo.out';
export const EASE_IN_OUT = 'expo.inOut';
