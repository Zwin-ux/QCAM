# QCAM

See where a tool holder hits a fixture, switch cutters at the same position, and replay the difference.

**Download the engineering preview** · [macOS Universal](https://github.com/Zwin-ux/QCAM/releases/download/v0.16.1-beta.1/QCAM-0.16.1-macOS.zip) · [Windows x64](https://github.com/Zwin-ux/QCAM/releases/download/v0.16.1-beta.1/QCAM-0.16.1-Windows.zip) · [Build from source](docs/handbook.md#build-and-test)

![The holder hits a fixture. Switching from 18 to 24 mm projection changes the simulated result.](docs/showcase.gif)

[Watch the 44-second demo](https://github.com/Zwin-ux/QCAM/releases/download/v0.16.1-beta.1/QCAM-Showcase.mp4) · [15-second cut](https://github.com/Zwin-ux/QCAM/releases/download/v0.16.1-beta.1/QCAM-Feed.mp4) · [Release notes and checksums](https://github.com/Zwin-ux/QCAM/releases/tag/v0.16.1-beta.1)

The Mac preview is ad hoc signed and unnotarized. The Windows build is unsigned and hasn't been tested on Windows. Follow your organization's software policy. [Testing status](docs/release.md)

Choose **Compare holders** on Home. Press **T** to switch between T23 and T27. Press **R** to replay. The example works offline without a Python installation or AI account.

[Create a plate](docs/start.md) · [Inspect STEP and Fusion files](docs/open-files.md) · [Measure and review a part](docs/suite.md) · [Connect a terminal agent](docs/agent.md)

QCAM checks limited three-axis geometry. It cannot verify the physical setup, approve machining or send commands to a machine.

[Report a reproducible problem](https://github.com/Zwin-ux/QCAM/issues/new) using synthetic files only. [License and credits](docs/handbook.md#license)
