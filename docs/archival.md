# Release archive checklist

1. Confirm the authors and licence with the owner. Set the citation version and date to the release being tagged. Run `cffconvert --validate` and check the tag against the package and citation.
2. Enable the repository in Zenodo with the owner's account. Publish the GitHub release and verify the archived source, release date, version and creators against that tag.
3. Record the concept DOI for citing the project across versions. Use the version DOI for reproducing results with one specific release. Never substitute one for the other.
4. Before adding a badge, open each identifier through https://doi.org/ and confirm the resulting record, version and repository. Leave unverified identifiers out. Repeat this check on every release.
