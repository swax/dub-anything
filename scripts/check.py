"""Command-line entry point for dubbing.qa.check."""

if __name__ == "__main__":
    import warnings

    # Keep library deprecation notices out of the command's short report.
    warnings.filterwarnings("ignore")
    from dubbing.qa.check import main

    main()
