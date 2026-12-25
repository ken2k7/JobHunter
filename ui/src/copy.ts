/** Every word Dad sees lives here and follows SPEC.md Section 17.8. */

/** "the Helper's laptop", or "Alex's laptop" when a name is set in Settings. */
const laptop = (name: string) => (name ? `${name}'s laptop` : "the Helper's laptop");
const askHelper = (name: string) => (name ? `Ask ${name}` : "Ask your Helper");

export const copy = {
  appName: "Job Helper",
  skipToContent: "Skip to the main content",
  sampleData: "Sample data. These are not real jobs.",
  saved: "Saved",
  saving: "Saving...",
  tryAgain: "Try again",
  cancel: "Cancel",
  close: "Close",
  notBuiltYet: "This part of the app is still being built.",

  nav: {
    label: "Main menu",
    menu: "Menu",
    jobs: "Jobs",
    batches: "Batches and files",
    profile: "My profile",
    settings: "Settings",
  },

  start: {
    opening: "Opening Job Helper...",
    signedOutTitle: "Please open Job Helper again",
    signedOut: "Close this window, then open Job Helper from the Start menu.",
    problemTitle: "Job Helper could not start",
  },

  errors: {
    offline: "Job Helper isn't answering. Close the window and open it again.",
    unexpected: "Something went wrong. Your saved work is safe. Please try again.",
    screenTitle: "This page could not be shown",
    notFoundTitle: "This page doesn't exist",
    notFound: "Choose a page from the menu.",
  },

  helper: {
    ready: "Ready to search",
    working: "Searching now",
    off: (name: string) => `${name || "Helper"}'s laptop is off`,
    needsHelp: (name: string) => `${name || "Your Helper"} needs to check their laptop`,
    notConnected: "The shared folder is not connected yet",
    folderMissing: "The shared folder can't be found",
    updateNeeded: "Job Helper needs an update",
  },

  jobs: {
    title: "Jobs",
    find: "Find new jobs",
    empty: 'No jobs yet. Press "Find new jobs" to start your first search.',
  },

  batches: {
    title: "Batches and files",
    empty: "Nothing here yet. After your first search, you will find your resumes and notes here.",
  },

  profile: {
    title: "My profile",
  },

  settings: {
    title: "Settings",
    textSize: "Text size",
    textSizes: { normal: "Normal", large: "Large", extra_large: "Extra large" },
    helperName: "Who helps you with Job Helper?",
    helperNameHint: "Their name is then used in messages. You can leave this empty.",
    connection: (name: string) => `Connection to ${laptop(name)}`,
    sharedFolder: "Shared folder",
    noFolder: "Not chosen yet",
    folderWorks: "This folder works.",
    folderFails: (name: string) =>
      `Job Helper can't save files in this folder. ${askHelper(name)} to check it.`,
    ownFolder: "This laptop also does the searching, so no shared folder is needed.",
    testConnection: "Test the connection",
    offline: (name: string) =>
      `You can still use your saved jobs. New searches start when ${laptop(name)} is on and online.`,
    files: "Your files",
    filesFolder: "Your resumes and notes are saved here:",
    about: "About",
    version: (version: string) => `Version ${version}`,
  },
} as const;
