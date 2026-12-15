set positional-arguments

# Run the OpenID Foundation RP plans against a local suite.
conformance *args:
    conformance/run.sh "$@"

# Run them against a remote suite, www.certification.openid.net by default.
conformance-remote *args:
    conformance/run.sh --remote "$@"
