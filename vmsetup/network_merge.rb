require_relative '../native/network_merge'
require 'ipaddr'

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

def vm_plan(candidate, uid, request)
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
    protected_rules = policy + (rules - policy)
    changes['rules'] = protected_rules unless protected_rules == rules
    add_unique(candidate, changes, 'proxies', alias_node)
    return [changes, {chain: [alias_name]}]
  end
  exact = rules.map do |rule|
    kind, network, target, = rule.to_s.split(',').map(&:strip)
    next unless kind == 'IP-CIDR' && target
    begin
      target if IPAddr.new(network) == IPAddr.new(ip) && IPAddr.new(network).prefix == 32
    rescue IPAddr::InvalidAddressError
      nil
    end
  end.compact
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
  changes = {'rules' => [generated_rule] + rules, 'proxies' => [alias_node] + proxies}
  [changes, result.merge(chain: [alias_name])]
end

def add_unique(config, changes, key, entry)
  rows = changes[key] || sequence(config[key])
  matching = rows.select { |item| item['name'] == entry['name'] }
  if key != 'listeners'
    other = key == 'proxies' ? 'proxy-groups' : 'proxies'
    require_config(sequence(config[other]).none? { |item| item['name'] == entry['name'] }, '专用代理名称冲突')
  end
  return if matching == [entry]
  require_config(matching.empty?, '已有同名专用配置与所选双跳不符，请检查当前订阅扩展')
  changes[key] = [entry] + rows
end

def route_plan(config, uid, request)
  changes, result = vm_plan(config, uid, request)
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
    build_plan(root, nil, nil, nil, vm: lambda do |candidate, uid|
      keys = %w[proxy-groups proxies proxy-providers mixed-port port socks-port redir-port tproxy-port
                external-controller external-controller-tls dns listeners]
      [{}, {active: Digest::SHA256.hexdigest(uid), candidate: bounded_tree(candidate.select { |k, _| keys.include?(k) })}]
    end)
  when 'plan'
    request = JSON.parse(STDIN.read)
    build_plan(root, stage, nil, nil, vm: ->(config, uid) { route_plan(config, uid, request) })
  else
    raise ConfigError, '未知的 Clash 离线操作'
  end
end
