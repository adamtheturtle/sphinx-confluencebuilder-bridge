"""
Sphinx extension to enable using directives and roles from Atlassian
Confluence® Builder for Sphinx in other Sphinx builders such as HTML.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import version
from typing import TypeGuard, TypeVar
from urllib.parse import urljoin

from beartype import beartype
from beartype.door import TypeHint
from docutils import nodes
from docutils.nodes import Node, system_message
from docutils.parsers.rst import directives
from docutils.parsers.rst.directives.parts import Contents
from docutils.parsers.rst.states import Inliner
from docutils.utils import SystemMessage
from sphinx.application import Sphinx
from sphinx.environment import BuildEnvironment
from sphinx.errors import ExtensionError
from sphinx.util.docutils import is_directive_registered, is_role_registered
from sphinx.util.typing import ExtensionMetadata

# The imported package does not publish typing metadata:
# https://github.com/useblocks/sphinx-simplepdf/issues/158
from sphinx_simplepdf.directives.pdfinclude import (  # pyright: ignore[reportMissingTypeStubs]
    PdfIncludeDirective,
)
from typing_extensions import override

_T = TypeVar("_T")


def _require_type(
    value: object, /, *, expected_type: type[_T], name: str
) -> _T:
    """Validate values provided by the document parser and extension."""
    if not isinstance(value, expected_type):
        msg = f"{name} must be a {expected_type.__name__}"
        raise ExtensionError(message=msg)
    return value


@beartype
def _contents_depth(*, max_level: object) -> int:
    """Return the HTML contents depth for a Confluence maximum level."""
    return _require_type(max_level, expected_type=int, name="max-level") + 1


@beartype
class _Contents(Contents):
    """A directive to put a table of contents in the page.

    Use this in place of the ``.. confluence_toc::`` directive, but they are
    not exactly the same. For example, the ``.. confluence_toc::`` directive
    does not render the page title.

    Using the ``:local:`` option with the ``.. confluence_toc::`` directive
    only renders the subsections of the current section, so we do not just use
    that.
    """

    option_spec = (
        Contents.option_spec.copy() if Contents.option_spec is not None else {}
    )
    option_spec["max-level"] = directives.nonnegative_int

    @override
    def run(self) -> list[Node]:
        """Run the directive."""
        # The ``depth`` option is used by the ``.. contents::`` directive,
        # while we use ``max-level`` for ``.. confluence_toc``..
        # Here we translate the ``max-level`` option to ``depth``.
        # We add 1 to the ``max-level`` option, as it includes the page title
        # in the HTML builder.
        #
        # The ``depth`` option has a default of "unlimited". See:
        # https://docutils.sourceforge.io/docs/ref/rst/directives.html#table-of-contents.
        default_depth = 1000
        max_level: object = self.options.pop("max-level", default_depth)
        depth = _contents_depth(max_level=max_level)
        self.options["depth"] = depth
        # In Confluence this directive shows and inline table of contents.
        # In the Furo HTML theme, the table of contents is shown in the
        # sidebar.
        # The Furo theme has a warning by default for the ``.. contents::``
        # directive.
        # We disable that warning for the ``.. confluence_toc::`` directive.
        self.options["class"] = [
            "this-will-duplicate-information-and-it-is-still-useful-here"
        ]
        return list(super().run())


@beartype
@dataclass(frozen=True, kw_only=True, slots=True)
class _MentionConfiguration:
    """Configuration used to render a Confluence mention."""

    users: dict[str, str] | None
    server_url: str | None


@beartype
def _environment(inliner: Inliner, /) -> BuildEnvironment:
    """Return a runtime-validated Sphinx build environment."""
    settings: Mapping[str, object] = vars(inliner.document.settings)
    return _require_type(
        settings["env"], expected_type=BuildEnvironment, name="env"
    )


def _is_mention_users(value: object, /) -> TypeGuard[dict[str, str]]:
    """Check the optional mapping from usernames to Confluence IDs."""
    return TypeHint(hint=dict[str, str]).is_bearable(obj=value)


@beartype
def _mention_configuration(
    *,
    users: object,
    server_url: object,
) -> _MentionConfiguration:
    """Return runtime-validated mention configuration."""
    if users is not None and not _is_mention_users(users):
        msg = "confluence_mentions must map usernames to Confluence user IDs"
        raise ExtensionError(message=msg)
    url = (
        None
        if server_url is None
        else _require_type(
            server_url, expected_type=str, name="confluence_server_url"
        )
    )
    return _MentionConfiguration(users=users, server_url=url)


# The role callback API returns nodes and messages as a tuple.
@beartype
def _link_role(  # noqa: NTR001
    # We allow multiple unused function arguments, to match the Sphinx API.
    role: str,
    rawtext: str,
    text: str,
    lineno: int,
    inliner: Inliner,
    /,
) -> tuple[list[Node], list[SystemMessage]]:
    """A role to create a link.

    Use this when the source uses ``confluence_link``, and we put in nodes
    which can be link checked.
    """
    del role
    del lineno
    del inliner
    link_text = text
    link_url = text
    node = nodes.reference(rawsource=rawtext, text=link_text, refuri=link_url)
    return [node], []


# The role callback API returns nodes and messages as a tuple.
@beartype
def _mention_role(  # noqa: NTR001
    # We allow multiple unused function arguments, to match the Sphinx API.
    role: str,
    rawtext: str,
    text: str,
    lineno: int,
    inliner: Inliner,
    /,
) -> tuple[list[Node], list[SystemMessage]]:
    """A role to create a mention link.

    On Confluence, mention links are rendered nicely with the user's
    full name, linking to their profile. For the HTML builder, we render
    a link with the user's user ID, linking to their profile.
    """
    del role
    del lineno
    link_text = f"@{text}"
    env = _environment(inliner)
    users: object = env.config["confluence_mentions"]
    server: object = env.config["confluence_server_url"]
    configuration = _mention_configuration(users=users, server_url=server)

    if configuration.server_url is None:
        message = (
            "The 'confluence_server_url' configuration value is required "
            "for the 'confluence_mention' role."
        )
        raise ExtensionError(message=message)

    if configuration.users is None or text not in configuration.users:
        mention_id = text
    else:
        mention_id: str = configuration.users[text]
    server_url = configuration.server_url
    if not server_url.endswith("/"):
        server_url = f"{server_url}/"
    link_url = urljoin(base=server_url, url=f"people/{mention_id}")
    node = nodes.reference(rawsource=rawtext, text=link_text, refuri=link_url)
    return [node], []


# The role callback API returns nodes and messages as a tuple.
@beartype
def _doc_role(  # noqa: NTR001
    role: str,
    rawtext: str,
    text: str,
    lineno: int,
    inliner: Inliner,
    /,
) -> tuple[list[Node], Sequence[system_message]]:
    """
    This role acts just like the ``:doc:`` role, linking to other
    documents in
    this project.
    """
    env = _environment(inliner)
    std_domain = env.get_domain(domainname="std")
    doc_role = std_domain.role(name="doc")
    assert doc_role is not None
    return doc_role(
        role,
        rawtext,
        text,
        lineno,
        inliner,
        options={},
        content=[],
    )


@beartype
def _connect_confluence_to_html_builder(app: Sphinx, /) -> None:
    """
    Allow ``sphinx-confluencebuilder`` directives and roles to be used
    with the
    HTML builder.
    """
    # ``sphinxcontrib-confluencebuilder`` registers directives and roles e.g.
    # for the ``confluence``, ``linkcheck`` and ``spelling`` builders based on
    # logic around translators.
    # See https://github.com/sphinx-contrib/confluencebuilder/pull/936/files.
    #
    # We do not want to duplicate that logic here, so we check if the
    # directives and roles are already registered.
    if any(
        [
            is_directive_registered(name="confluence_toc"),
            is_directive_registered(name="confluence_viewpdf"),
            is_role_registered(name="confluence_link"),
            is_role_registered(name="confluence_doc"),
            is_role_registered(name="confluence_mention"),
        ]
    ):
        return
    app.add_directive(name="confluence_toc", cls=_Contents)
    if app.builder.format == "html":
        # This uses ``iframe`` which is only supported by builders which
        # produce HTML output. We therefore check the builder's output
        # ``format`` rather than its ``name`` so that HTML-family builders
        # such as ``dirhtml`` and ``singlehtml`` are also supported.
        app.add_directive(name="confluence_viewpdf", cls=PdfIncludeDirective)
    app.add_role(name="confluence_link", role=_link_role)
    app.add_role(name="confluence_doc", role=_doc_role)
    app.add_role(name="confluence_mention", role=_mention_role)


@beartype
def setup(app: Sphinx, /) -> ExtensionMetadata:
    """
    Allow ``sphinx-confluencebuilder`` directives and roles to be used
    with the
    HTML builder.
    """
    _ = app.connect(
        event="builder-inited",
        callback=_connect_confluence_to_html_builder,
    )
    return {
        "parallel_read_safe": True,
        "parallel_write_safe": True,
        "version": version(
            distribution_name="sphinx-confluencebuilder-bridge"
        ),
    }
