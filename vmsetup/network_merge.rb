require_relative '../native/network_merge'
require 'ipaddr'

# Only recognize complete, side-effect-free rule templates. Never load JavaScript.
require 'strscan'
require 'set'

module HostRules
  SITES = %w[google google-gemini youtube].freeze
  TOKEN = %r{[a-zA-Z_]\w*|[0-9]+|===|!==|=>|\?\.|\|\||&&|[.,;=(){}\[\]!]|
             "[^"\\\n]*"|'[^'\\\n]*'|`[^`\\]*`|/[^/\n]+/i?}x
  DOMAIN_PART = /(?:[a-z0-9-]|\\\.|\[0-3\])+/
  LABEL = /(?:#{DOMAIN_PART}|(?:#{DOMAIN_PART})?\[a-z0-9-\]\*(?:#{DOMAIN_PART})?)/
  BRANCH = /\(\?:\^\|\\\.\)\(\?:#{LABEL}(?:\|#{LABEL})*\)/
  DOMAIN = /\A#{BRANCH}\\\.\|#{BRANCH}\$\z/
  KEYWORDS = /\A\^\((?:\?:)?#{DOMAIN_PART}(?:\|#{DOMAIN_PART})*\)\$\z/

  def self.tokens(text)
    return unless text.valid_encoding? && text.bytesize <= 128 * 1024
    scanner = StringScanner.new(text.gsub(/\r\n?|[\u2028\u2029]/, "\n"))
    result = []
    until scanner.eos?
      gap = scanner.scan(%r{(?:[ \t\n]+|//[^\n]*|/\*.*?\*/)*}m)
      break if scanner.eos?
      token = scanner.scan(TOKEN)
      return unless token && !(gap.include?("\n") && (result.last == 'return' || token == '=>'))
      token = '"' + token[1...-1] + '"' if token.start_with?("'")
      result << token
    end
    result
  end

  # Placeholders are individual tokens. A literal cannot consume adjacent code.
  TEMPLATE = tokens(<<~'JS')
    const target = TARGET;
    if (!config["proxy-groups"]?.some(group => group.name === target) || !Array.isArray(config.rules)) {
      return config;
    }
    const googleKeywords = KEYWORDS;
    const googleDomain = DOMAIN;
    const otherGoogleDomains = new Set(DOMAINS.trim().split(/\s+/));
    const siteRules = [A, B, C].map(site => `GEOSITE,${site},${target}`);
    const rules = config.rules.map(rule => {
      const parts = rule.split(",");
      const [type, value, policy] = parts.map(part => part.trim());
      const googleRule = policy === POLICY ||
        (type === "DOMAIN-KEYWORD" && googleKeywords.test(value)) ||
        ((type === "DOMAIN" || type === "DOMAIN-SUFFIX") &&
          (googleDomain.test(value) || otherGoogleDomains.has(value.toLowerCase()))) ||
        (type === "IP-CIDR" && [NET1, NET2].includes(value));
      if (googleRule && policy !== target) { parts[2] = target; return parts.join(","); }
      return rule;
    });
    config.rules = siteRules.concat(rules.filter(rule => !siteRules.includes(rule)));
  JS

  def self.literal(token)
    token[1...-1] if token && token.match?(/\A"[^"\x00-\x1f]+"\z/)
  end

  def self.prepend(body, rules, groups)
    if body.first(6) == %w[config . rules . unshift (]
      body.shift(6)
      return unless body.pop(2) == [')', ';']
    elsif body.shift(5) == ['config', '.', 'rules', '=', '[']
      if body.last(2) == [']', ';']
        return unless body.pop(9) == [',', '.', '.', '.', 'config', '.', 'rules', ']', ';']
      else
        return unless body.pop(9) == [']', '.', 'concat', '(', 'config', '.', 'rules', ')', ';']
      end
    else
      return
    end
    added = []
    body.each_slice(2) do |token, comma|
      rule = literal(token)
      return unless rule && (!comma || comma == ',')
      kind, site, target, extra = rule.split(',', -1)
      return unless kind == 'GEOSITE' && SITES.include?(site) && target && !extra &&
                    (groups.count(target) == 1 || %w[DIRECT REJECT REJECT-DROP].include?(target))
      added << rule
    end
    added + rules unless added.empty?
  end

  def self.mapped(body, rules, groups, protected)
    values = {}
    return unless body.size == TEMPLATE.size
    TEMPLATE.zip(body).each do |key, value|
      if key.match?(/\A[A-Z][A-Z0-9]*\z/)
        values[key] = value
      elsif key != value
        return
      end
    end
    target, policy, a, b, c, net1, net2 = values.values_at('TARGET', 'POLICY', 'A', 'B', 'C', 'NET1', 'NET2').map { |v| literal(v) }
    return unless target && !target.include?(',') && groups.count(target) == 1 &&
                  policy && !%w[REJECT REJECT-DROP].include?(policy) && [a, b, c].compact.sort == SITES.sort
    nets = [net1, net2]
    return unless nets.all? { |net| net && net.match?(%r{\A[0-9.]+/16\z}) && IPAddr.new(net).ipv4? }
    domains = values['DOMAINS']
    return unless domains.match?(/\A`[a-zA-Z0-9.\- \t\n]+`\z/)
    other = domains[1...-1].split.to_set
    # Only literal alternatives, anchored boundaries and one bounded-alphabet wildcard per label.
    keyword, domain = values.values_at('KEYWORDS', 'DOMAIN').map do |token|
      return unless token.start_with?('/') && token.end_with?('/i') && token.bytesize <= 8192
      token[1...-2]
    end
    return unless KEYWORDS.match?(keyword) && DOMAIN.match?(domain)
    keywords = Regexp.new(keyword, Regexp::IGNORECASE)
    suffix = Regexp.new(domain, Regexp::IGNORECASE)
    rewrite = proc do |rule|
      parts = rule.split(',', -1)
      type, value, action = parts.map(&:strip)
      next rule unless value && action
      if action != target && (action == policy || (type == 'DOMAIN-KEYWORD' && keywords.match?(value)) ||
         (%w[DOMAIN DOMAIN-SUFFIX].include?(type) && (suffix.match?(value) || other.include?(value.downcase))) ||
         (type == 'IP-CIDR' && nets.include?(value)))
        # Never reinterpret a VM pin or an existing denial as an ordinary policy.
        return if %w[REJECT REJECT-DROP].include?(action) || (type == 'IP-CIDR' && value.end_with?('/32'))
        parts[2] = target
      end
      parts.join(',')
    end
    sites = [a, b, c].map { |site| "GEOSITE,#{site},#{target}" }
    return unless protected.map(&rewrite) == protected
    sites + (rules.map(&rewrite) - sites)
  end

  def self.apply(scripts, candidate, protected)
    groups = sequence(candidate['proxy-groups']).map { |row| mapping(row)['name'] }
    rules = candidate.fetch('rules', [])
    return unless rules.is_a?(Array) && rules.all? { |rule| rule.is_a?(String) }
    changed = false
    scripts.each do |script|
      body = tokens(script)
      return unless body
      next if body.empty?
      return unless body.shift(3) == %w[function main (]
      arg = body.shift
      return unless %w[config c].include?(arg)
      body.shift(2) if body.first(2) == [',', 'profileName']
      body.pop if body.last == ';'
      return unless body.shift(2) == [')', '{'] && body.pop == '}'
      body.pop if body.last == ';'
      return unless body.pop(2) == ['return', arg]
      next if body.empty?
      return unless arg == 'config' && !changed && candidate.key?('rules')
      changed = true
      rules = body.first == 'const' ? mapped(body, rules, groups, protected) : prepend(body, rules, groups)
      return unless rules
    end
    rules
  rescue RegexpError, IPAddr::Error
    nil
  end
end


def bounded_tree(value, remaining = [100_000, 16 * 1024 * 1024], depth = 0)
  remaining[0] -= 1
  remaining[1] -= value.bytesize if value.is_a?(String)
  require_config(remaining.all? { |count| count >= 0 } && depth < 48,
                 '订阅 YAML 结构超过离线读取限制')
  case value
  when Hash
    value.each do |key, item|
      require_config(key.is_a?(String), 'Clash YAML 包含无效字段')
      bounded_tree(key, remaining, depth + 1)
      bounded_tree(item, remaining, depth + 1)
    end
  when Array
    value.each { |item| bounded_tree(item, remaining, depth + 1) }
  end
  value
end

def pinned_chain(target, node, proxies, groups, seen = [])
  return nil if seen.include?(target) || seen.size >= 8
  return [target] if proxies.count(node) == 1 && target == node['name'] &&
                     proxies.count { |row| row['name'] == target } == 1 && groups.none? { |row| row['name'] == target }
  matches = groups.select { |row| row['name'] == target }
  return nil if matches.size != 1 || proxies.any? { |row| row['name'] == target }
  group = matches.first
  return nil unless group['type'] == 'select' && sequence(group['proxies']).size == 1 &&
                    sequence(group['use']).empty? &&
                    %w[include-all include-all-proxies include-all-providers dialer-proxy].none? { |key| group[key] }
  tail = pinned_chain(group['proxies'].first, node, proxies, groups, seen + [target])
  [target] + tail if tail
end

def exact_targets(rules, ip)
  rules.map do |rule|
    kind, network, target, = rule.to_s.split(',').map(&:strip)
    next unless kind == 'IP-CIDR' && target
    begin
      target if IPAddr.new(network) == IPAddr.new(ip) && IPAddr.new(network).prefix == 32
    rescue IPAddr::InvalidAddressError
      nil
    end
  end.compact
end

# Verge can add new proxies to the very selector a VM uses as its fixed first hop.
def vm_pins(config, bindings)
  return [] if bindings.empty?
  proxies = sequence(config['proxies'])
  groups = sequence(config['proxy-groups'])
  nodes = proxies.map { |node| [Digest::SHA256.hexdigest(node['name'].to_s), node] }.to_h
  bindings.map do |ip, digest|
    node = nodes[digest]
    next unless node
    targets = exact_targets(sequence(config['rules']), ip)
    next unless targets.size == 1
    path = pinned_chain(targets.first, node, proxies, groups)
    [ip, path] if path
  end.compact
end

# Follow only existing listener and dedicated host dependencies. An unrelated
# subscription selector may legitimately receive Verge's appended proxies.
def listener_groups(config, host_groups)
  groups = sequence(config['proxy-groups']).group_by { |row| row['name'] }
  nodes = sequence(config['proxies']).group_by { |row| row['name'] }
  pending = sequence(config['listeners']).map { |row| row['proxy'] }.compact
  pending.concat(host_groups)
  pending.concat(groups.keys.select { |name| name.to_s.start_with?('asvm-host-') })
  seen = Set.new
  protected = []
  until pending.empty?
    name = pending.pop
    next unless seen.add?(name)
    groups.fetch(name, []).each do |group|
      protected << group
      pending.concat(sequence(group['proxies']))
    end
    nodes.fetch(name, []).each do |node|
      pending << node['dialer-proxy'] if node['dialer-proxy']
    end
  end
  protected
end

def guard_prefix(rules, policy)
  # The previous release omitted just this IPv4 range, before the IPv6 rule.
  legacy = policy - ['IP-CIDR,153.61.224.0/22,REJECT,no-resolve']
  [policy, legacy].find { |prefix| rules.take(prefix.size) == prefix } || []
end

def vm_plan(candidate, uid, request, prefix)
  require_config("clash-#{Digest::SHA256.hexdigest(uid)[0, 24]}" == request['active'] || !request['active'],
                 '当前订阅已切换，请重新检测并选择首跳节点')
  require_config(candidate.fetch('mode', 'rule').to_s.downcase == 'rule', '请在 Clash Verge 切换到规则模式后重新检测')
  port = %w[mixed-port port].map { |key| candidate[key].to_s }.find { |value| value.match?(/\A[1-9]\d{0,4}\z/) && value.to_i <= 65535 }
  require_config(port || request['route'], '请先在 Clash Verge 启用普通 mixed 或 HTTP 监听')
  ip = request['ip']
  proxies = sequence(candidate['proxies']).map { |row| mapping(row) }
  groups = sequence(candidate['proxy-groups']).map { |row| mapping(row) }
  rules = sequence(candidate['rules'])
  node = request['node']
  alias_name = request['alias']
  alias_node = node.merge('name' => alias_name)
  if request['protect']
    changes = {}
    policy = request['protect']
    # An existing whole-list override can only be reused, never extended.
    unless (prefix || rules).take(policy.size) == policy
      deny = policy.grep(/\AIP-CIDR,/).map { |rule| IPAddr.new(rule.split(',')[1]) }
      pinned = vm_pins(candidate, request.fetch('bindings', [])).map(&:first)
      rules.each do |rule|
        kind, network, target = rule.to_s.split(',').map(&:strip)
        next unless kind == 'IP-CIDR' && (target.to_s.start_with?('asvm-vm-') || pinned.include?(network.to_s.split('/').first))
        require_config(deny.none? { |range| range.include?(IPAddr.new(network)) },
                       '主机防直连规则会覆盖已有 VM 的首跳规则，请核对落地地址')
      end
      changes['rules'] = policy
    end
    add_unique(candidate, changes, 'proxies', alias_node)
    return [changes, {chain: [alias_name]}]
  end
  guard = request.fetch('guard', [])
  keep = guard_prefix(rules, guard)
  unless keep.empty?
    require_config(guard.grep(/\AIP-CIDR,/).none? { |rule| IPAddr.new(rule.split(',')[1]).include?(ip) },
                   'VM 落地地址与主机防直连规则冲突，请核对落地地址')
  end
  exact = exact_targets(rules, ip)
  generated_rule = "IP-CIDR,#{ip}/32,#{alias_name},no-resolve"
  result = {port: port.to_i}
  unless exact.empty?
    require_config(exact.size == 1, '落地接入地址有重复的精确规则，请先处理 Clash 路由冲突')
    target = exact.first
    if target == alias_name
      route = pinned_chain(target, alias_node, proxies, groups)
    elsif request['active']
      route = pinned_chain(target, node, proxies, groups)
    end
    require_config(route, '落地接入地址已有不同的路由，请先处理 Clash 或其他实例的规则冲突')
    return [{}, result.merge(chain: route)]
  end
  require_config(!proxies.any? { |row| row['name'] == alias_name } && !groups.any? { |row| row['name'] == alias_name },
                 'VM 首跳代理名称已存在，请先检查旧规则')
  changes = {'rules' => keep + [generated_rule], 'proxies' => [alias_node]}
  [changes, result.merge(chain: [alias_name])]
end

def add_unique(config, changes, key, entry)
  rows = sequence(config[key]) + changes.fetch(key, [])
  matching = rows.select { |item| item['name'] == entry['name'] }
  if key != 'listeners'
    other = key == 'proxies' ? 'proxy-groups' : 'proxies'
    require_config(sequence(config[other]).none? { |item| item['name'] == entry['name'] }, '专用代理名称冲突')
  end
  return if matching == [entry]
  require_config(matching.empty?, '已有同名专用配置与所选双跳不符，请检查当前订阅扩展')
  (changes[key] ||= []) << entry
end

def route_plan(config, uid, request, prefix)
  changes, result = vm_plan(config, uid, request, prefix)
  route = request['route']
  return [changes, result] unless route
  route['proxies']['dialer-proxy'] = result[:chain].last
  listener = route['listeners']
  port = listener['port']
  ports = %w[mixed-port port socks-port redir-port tproxy-port]
  endpoints = config.values_at('external-controller', 'external-controller-tls')
  endpoints << mapping(config['dns'])['listen'] if mapping(config['dns'])['enable']
  conflicts = sequence(config['listeners']).select { |item| port_in?(item['port'], port) }
  require_config(ports.none? { |key| port_in?(config[key], port) } &&
                 endpoints.compact.none? { |addr| addr.to_s.end_with?(":#{port}") } &&
                 (conflicts.empty? || conflicts == [listener]), '专用端口与已有监听冲突')
  route.each { |key, entry| add_unique(config, changes, key, entry) }
  if changes['listeners']
    changes['listeners'] += sequence(config['listeners'])
  end
  [changes, result.merge(port: port, new_listener: conflicts.empty?)]
end

mode, root, stage = ARGV
run_merge do
  case mode
  when 'parse'
    JSON.generate(bounded_tree(Document.new(STDIN.read).value))
  when 'filter'
    positive, negative, names = JSON.parse(STDIN.read)
    include_pattern = Regexp.new(positive)
    exclude_pattern = Regexp.new(negative) unless negative.empty?
    JSON.generate(names.select { |name| include_pattern.match?(name) && !exclude_pattern&.match?(name) })
  when 'host-options'
    build_plan(root, nil, nil, nil, options_only: true)
  when 'host-route'
    build_plan(root, nil, nil, nil, options_only: true, host_policy: JSON.parse(STDIN.read))
  when 'plan'
    request = JSON.parse(STDIN.read)
    pins = nil
    protected_groups = nil
    bindings = request.fetch('bindings', [])
    policy = request['protect'] if request['route']
    build_plan(root, stage, nil, nil, host_policy: policy, vm: lambda do |config, uid, prefix|
      changes, result = route_plan(config, uid, request, prefix)
      if pins
        require_config((pins - vm_pins(config, bindings)).empty?,
                       '本次更新会改变已有 VM 的固定首跳，请先为该 VM 配置独立首跳并重载')
        require_config((protected_groups - sequence(config['proxy-groups'])).empty?,
                       '本次更新会改变已有监听或主机的代理组，请先为该监听配置独立代理组并重载')
      elsif !changes.empty?
        pins = vm_pins(config, bindings)
        protected_groups = listener_groups(config, request.fetch('host_groups', []))
      end
      [changes, result]
    end)
  else
    raise ConfigError, '未知的 Clash 离线操作'
  end
end
