/** Stands in for the demo in every build that isn't the demo, so that none of it is shipped there. */
export const send = (): never => {
  throw new Error("The demo isn't part of this build");
};
export const listen = send;
