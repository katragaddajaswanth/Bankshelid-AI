# BankShield AI

**Visual impersonation detection for bank login pages, without a reference copy of the genuine portal.**

BankShield AI is a project exploring how to assess suspected bank login pages when the genuine page is not available for comparison.

## Overview

Phishing pages can imitate the appearance of legitimate banking portals. A convincing copy can make it difficult for users to distinguish a genuine login page from an impersonation attempt.

Traditional visual similarity tools often compare a suspicious page with a known legitimate page. That approach depends on having a suitable reference image or page available.

BankShield AI takes a different approach: **the submitted page is the starting point, and a copy of the bank’s genuine login page is not a required input.**

## Why reference-free detection?

A reference-based workflow assumes that the person investigating a suspicious page can obtain the genuine page first.

That is not always practical. A user may have only a suspicious URL or screenshot. If they already have access to the genuine login portal, they can navigate directly to it rather than compare two pages.

BankShield AI is designed around this gap.

| Reference-based comparison | BankShield AI’s intended approach |
|---|---|
| Requires a known legitimate page | Does not require a reference copy |
| Measures resemblance between two pages | Assesses the submitted page independently |
| Depends on the availability of a suitable baseline | Starts with the evidence the user provides |
| Reports similarity to a reference | Aims to report possible impersonation indicators |

A reference-free assessment does not establish that a page is genuine or fraudulent. It provides evidence for further investigation.

## How it works

At a conceptual level, the workflow has four stages:

1. **Submission:** The user provides a website URL and supporting files, such as a screenshot or HTML document.
2. **Evidence assessment:** The system examines the submitted material without requiring a copy of the legitimate bank portal.
3. **Findings:** The system reports the indicators it can support from the available evidence and identifies gaps in that evidence.
4. **Reporting:** The user can review the findings, record notes, and export the report.

### Reference-free assessment

The intended detection component evaluates the submitted page on its own rather than measuring its resemblance to a stored image of a genuine bank website.

**Implementation details:** `<describe the implemented assessment method, model if applicable, supported inputs, and how findings are produced>`

**Current implementation status:** `<state which automated checks are implemented and which remain planned>`

## Features

- Website URL submission
- Screenshot upload and preview
- Supporting file attachments
- Submission history
- Automated evidence reporting, where implemented
- Manual review with reviewer notes and timestamps
- Dashboard statistics
- JSON and text report downloads
- Printable reports

## Installation

### Prerequisites

- `<your-language>` — version `<version>`
- `<package-manager>`
- Git

### 1. Clone the repository

```bash
git clone <repository-url>
cd <repository-directory>
```

### 2. Install dependencies

```bash
<dependency-install-command>
```

### 3. Configure the application

```bash
<configuration-command>
```

Refer to `<configuration-file>` for required settings.

### 4. Start the application

```bash
<start-command>
```

Open `<local-application-url>` in your browser.

## Usage

### Submit a page

1. Open the dashboard.
2. Enter the website URL.
3. Upload a screenshot and any supported supporting files.
4. Submit the page.
5. Open the generated report to inspect the available findings.

### Example input

The following is a fictional submission for demonstration purposes.

| Field | Example |
|---|---|
| Submission title | Demo Bank Login |
| Website URL | `https://demo-bank.example/login` |
| Screenshot | `demo-login.png` |
| Supporting file | `demo-login.html` |
| Notes | Fictional page for testing the submission workflow. |

### Example output

The following illustrates the intended report format. It is not a measured detection result.

```json
{
  "submission_title": "Demo Bank Login",
  "website_url": "https://demo-bank.example/login",
  "assessment": "Limited evidence",
  "findings": [],
  "limitations": [
    "Insufficient supporting evidence for an assessment."
  ],
  "review_status": "Pending review"
}
```

Replace this example with an actual report from the application once the output schema is finalized.

## Project structure

```text
<repository-directory>/
├── app.py
├── requirements.txt
├── database.db
├── templates/
├── static/
│   ├── css/
│   └── js/
├── tests/
└── uploads/
```

`<Update this tree to match the current repository and include the detection component’s location.>`

## Testing

Run the automated test suite:

```bash
<test-command>
```

The test suite should cover:

- Submission validation
- Supported file uploads
- Report generation and downloads
- Review updates and persistence
- Dashboard statistics
- Error handling

**Detection evaluation:** `<describe the evaluation dataset, test methodology, and measured results, if available>`

## Limitations

- A reference-free assessment cannot independently establish whether a website belongs to a particular bank.
- Legitimate pages may share visual or structural characteristics with impersonation pages.
- A convincing impersonation page may not present recognizable indicators.
- Incomplete screenshots or missing supporting files can limit the assessment.
- A report with no identified indicators is not a guarantee that a page is safe.

### False positives and false negatives

A false positive occurs when a legitimate page is flagged as suspicious. A false negative occurs when an impersonation page is not flagged.

Both outcomes are possible. Findings should be treated as supporting evidence, not as a definitive verdict.

## Responsible use

BankShield AI is intended for authorized security research, education, and defensive assessment.

- Use test pages and files you are authorized to examine.
- Do not upload real customer credentials, session tokens, or other sensitive information.
- Do not use the project to create or distribute deceptive login pages.
- Independently verify findings before taking action against a website.
- Follow applicable laws and organizational policies.

## Contributing

Contributions are welcome.

1. Fork the repository.
2. Create a branch for your change.
3. Make your changes and add relevant tests.
4. Run the test suite.
5. Submit a pull request describing the change and its verification.

For bug reports, include steps to reproduce the issue, the expected behavior, and the observed behavior. Use fictional or sanitized examples.

For security-sensitive issues, follow `<private security reporting process>` rather than opening a public issue.

