/** Every word Dad sees lives here and follows SPEC.md Section 17.8. */

/** "the Helper's laptop", or "Alex's laptop" when a name is set in Settings. */
const laptop = (name: string) => (name ? `${name}'s laptop` : "the Helper's laptop");
const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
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

  requests: {
    waiting: "Waiting to start",
    offline: (name: string) =>
      `Your request is saved. It will start when ${laptop(name)} is on and online.`,
    running: "Working on it",
    cancel: "Stop",
  },

  resume: {
    choose: "Choose your resume",
    chooseAnother: "Choose another file",
    hint: "A Word file (.docx) or a PDF saved from Word.",
    reading: "Reading your file...",
    chosen: (name: string) => `Your resume: ${name}`,
    copyKept: "A copy is kept with your files. The original stays where it is.",
  },

  contact: {
    fullName: "Full name",
    email: "Email",
    phone: "Phone",
    city: "City and country",
    address: "Street address",
    linkedin: "LinkedIn address",
    otherLinks: "Other personal links",
    otherLinksHint: "One on each line, for example your own website.",
    optional: "You can leave this empty.",
    found: "I found these in your resume. Please correct anything that is wrong.",
    stays: "These details stay on this laptop. They are only added to your finished resumes here.",
    save: "Save contact details",
  },

  preview: {
    label: "The text that will be sent",
    explain: (name: string) =>
      `This is exactly what will be sent to ${laptop(name)} and its AI. ` +
      "Your name, phone, email, address and links are replaced with words in brackets.",
    canIdentify: "Your work history can still show who you are.",
    correct:
      "Is there something else that should not be sent? Remove it from your resume file, then choose the file again.",
    send: "Send this text",
    sendAgain: "Send this text again",
    changed: "The text has changed. Please read it again before you send it.",
  },

  profile: {
    title: "My profile",
    tabs: "Parts of my profile",
    details: "Resume details",
    contact: "Contact details",
    none: "No profile yet. Add your resume to start.",
    add: "Add your resume",
    replace: "Use a new resume",
    replaceTitle: "Use a new resume",
    approved: "Your profile is approved.",
    draft: "Please read everything, correct mistakes, then approve your profile.",
    changed: "You changed your profile. Approve it, so new searches use the changes.",
    approve: "Approve profile",
    discard: "Undo all changes",
    discardTitle: "Undo all changes?",
    discardText: "Your approved profile stays as it is. The changes after it are deleted.",
    questions: "Please check these points",
    readingTitle: "Your resume is being read",
    readingLeave: "This can take a few minutes. You can go on and come back later.",
    failed: "Reading your resume didn't finish. Please try again.",
    stopped: "You stopped this.",
    notSaved: "Your last change is not saved yet. Please correct the marked fields.",
    removed: "Removed.",
    undo: "Undo",
    remove: (what: string) => `Remove ${what}`,
    removeItem: "Remove",

    headline: "Headline",
    headlineHint: "One line that says what you do.",
    summary: "Summary",
    summaryPoint: "Summary point",
    addSummaryPoint: "Add a summary point",
    experience: "Work experience",
    employer: "Employer",
    jobTitle: "Job title",
    location: "Location",
    from: "From",
    to: "To",
    current: "I still work here",
    points: "What you did",
    point: "Point",
    addPoint: "Add a point",
    addExperience: "Add a job",
    newExperience: "New job",
    education: "Education",
    institution: "School or college",
    qualification: "Qualification",
    addEducation: "Add education",
    newEducation: "New education",
    skills: "Skills",
    skill: "Skill",
    aliases: "Other names for it",
    addSkill: "Add a skill",
    certifications: "Certificates and licences",
    certificate: "Certificate or licence",
    issuer: "Given by",
    year: "Date",
    expires: "Valid until",
    addCertification: "Add a certificate",
    languages: "Languages",
    language: "Language",
    level: "Level",
    addLanguage: "Add a language",
    month: "Month",
    noMonth: "No month",
    yearField: "Year",
  },

  setup: {
    title: "Set up Job Helper",
    step: (number: number, count: number) => `Step ${String(number)} of ${String(count)}`,
    back: "Back",
    next: "Next",
    later: "Finish later",
    doLater: "Do this later",
    notFinished: "Setup is not finished yet.",
    continue: "Continue setup",
    welcome: {
      title: "Welcome to Job Helper",
      text: "Job Helper finds open jobs that fit your experience. It prepares a resume and short notes for each one. You choose where to apply.",
      staysTitle: "What stays on this laptop",
      stays: [
        "Your name, phone, email, address and personal links",
        "Your original resume and all finished files",
        "Your notes and the status of each job",
      ],
      leavesTitle: "What is sent when you search",
      leaves: (name: string) => [
        `Your work history without your contact details, to ${laptop(name)} and its AI`,
        "The kind of work, places and companies you are interested in",
      ],
      askFirst: "You see your resume text and agree before it is sent the first time.",
    },
    folder: {
      title: "Connect the shared folder",
      text: (name: string) =>
        `This laptop and ${laptop(name)} exchange files through one shared folder. ${askHelper(name)} which folder to choose.`,
    },
    resume: { title: "Add your resume" },
    contact: { title: "Check your contact details" },
    preview: { title: "Check what will be sent" },
    profile: { title: "Check your profile" },
    chat: {
      title: "AI chat",
      text: (name: string) =>
        `Later you can ask questions about a job in a chat. ${askHelper(name)} to connect it in Settings. Job Helper works without it.`,
      skip: "Skip for now",
    },
    ready: {
      title: "You are ready",
      text: "Everything is set up. You can change all of it later in My profile and Settings.",
      almostTitle: "Almost ready",
      noProfile: "Your profile is not approved yet. New searches need it.",
      goToProfile: "Go to my profile",
      finish: "Go to my jobs",
    },
  },

  /** What is wrong with one field. The names come from the server. */
  problems: {
    missing: "Please fill this in.",
    string_too_short: "Please fill this in.",
    string_pattern_mismatch: "Use a year with four numbers, such as 2019.",
    not_an_email: "Please check this email address.",
    not_a_phone: "Please check this phone number.",
    name: "Your name can't be sent. Please remove it here.",
    email: "An email address can't be sent. Please remove it here.",
    phone: "A phone number can't be sent. Please remove it here.",
    address: "Your address can't be sent. Please remove it here.",
    link: "Your personal link can't be sent. Please remove it here.",
    other: "Please check this.",
  } as Record<string, string>,

  settings: {
    title: "Settings",
    textSize: "Text size",
    textSizes: { normal: "Normal", large: "Large", extra_large: "Extra large" },
    helperName: "Who helps you with Job Helper?",
    helperNameHint: "Their name is then used in messages. You can leave this empty.",
    connection: (name: string) => `Connection to ${laptop(name)}`,
    sharedFolder: "Shared folder",
    noFolder: "Not chosen yet",
    chooseFolder: "Choose folder",
    changeFolder: "Choose another folder",
    changeFolderTitle: "Choose another shared folder?",
    changeFolderText: (name: string) =>
      `Searches only work when both laptops use the same folder. ${askHelper(name)} before you change it.`,
    folderNew: (name: string) =>
      `${sentence(laptop(name))} has not used this folder yet. Check that it is the right one.`,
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
