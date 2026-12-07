"""
Sphinx extension to enable using directives and roles from Atlassian
Confluence® Builder for Sphinx in other Sphinx builders such as HTML.
"""

from dataclasses import dataclass
from importlib.metadata import version
from typing import TypeGuard, TypeVar
from urllib.parse import urljoin

from beartype import beartype
from beartype.door import TypeHint
from docutils import nodes
from docutils.nodes import Node
from docutils.parsers.rst import directives
from docutils.parsers.rst.directives.parts import Contents
from docutils.parsers.rst.roles import GenericRole
from sphinx.application import Sphinx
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


class _ConfluenceLink(nodes.Inline, nodes.TextElement):
    """A link awaiting conversion to a standard reference."""


class _ConfluenceMention(nodes.Inline, nodes.TextElement):
    """A team mention awaiting the configured Confluence URL."""


@beartype
def _mention_link(*, app: Sphinx, text: str) -> str:
    """Resolve a mention using the current project's configuration."""
    users: object = app.config["confluence_mentions"]
    server: object = app.config["confluence_server_url"]
    configuration = _mention_configuration(users=users, server_url=server)
    if configuration.server_url is None:
        message = (
            "The 'confluence_server_url' configuration value is required "
            "for the 'confluence_mention' role."
        )
        raise ExtensionError(message=message)
    mention_id = (
        text
        if configuration.users is None
        else configuration.users.get(text, text)
    )
    server_url = configuration.server_url
    if not server_url.endswith("/"):
        server_url = f"{server_url}/"
    return urljoin(base=server_url, url=f"people/{mention_id}")


@beartype
def _resolve_fallback_roles(app: Sphinx, doctree: nodes.document) -> None:
    """Replace the parser's inline role nodes with ordinary references."""
    for link in list(doctree.findall(condition=_ConfluenceLink)):
        text = link.astext()
        link.replace_self(
            new=nodes.reference(
                rawsource=link.rawsource, text=text, refuri=text
            )
        )
    for mention in list(doctree.findall(condition=_ConfluenceMention)):
        text = mention.astext()
        mention.replace_self(
            new=nodes.reference(
                rawsource=mention.rawsource,
                text=f"@{text}",
                refuri=_mention_link(app=app, text=text),
            )
        )


@beartype
def _connect_confluence_to_html_builder(app: Sphinx) -> None:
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
    app.add_role(
        name="confluence_link",
        role=GenericRole(
            role_name="confluence_link", node_class=_ConfluenceLink
        ),
    )
    standard_domain = app.env.get_domain(domainname="std")
    doc_role = standard_domain.role(name="doc")
    assert doc_role is not None
    app.add_role(name="confluence_doc", role=doc_role)
    app.add_role(
        name="confluence_mention",
        role=GenericRole(
            role_name="confluence_mention", node_class=_ConfluenceMention
        ),
    )
    _ = app.connect(event="doctree-read", callback=_resolve_fallback_roles)


@beartype
def setup(app: Sphinx) -> ExtensionMetadata:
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
